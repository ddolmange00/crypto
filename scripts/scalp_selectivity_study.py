"""1m 스캘프 selectivity 검증 (주인님 2026-06-08, 메이커 연구 후속 — 논리적 연속).

메이커 연구 결론: "make-or-break = 신호 selectivity. raw 1m 이벤트는 −EV. 실거래 게이트 =
선별 subset 이 +EV 인지 입증." → 본 하니스가 그 입증/반증 도구.

질문: 1m 급등락 이벤트(−EV)에 **선별 필터**(geometry/volume/HTF) 를 입히면 *out-of-sample 에서*
+EV 로 뒤집히는가? (과적합 방어: train/test 시간분할 + held-out 심볼 + 다중비교 인지.)

⚠️ 한계(정직): 1m kline 캐시엔 order-flow(CVD/OI/TFI/taker imbalance) 없음. 본 하니스는
**geometry+volume+HTF-trend selectivity(필요조건)** 만 검증. live flow-confirm(충분조건)은 별도 observe.

재사용(0-A, divergence 방지): maker_fill_simulator 의 Bar/load/forward_outcome/maker_fill(Codex 검증완료)
+ mean_reversion_scalp_study.rsi_series. 본 스크립트는 *피처+필터+split* 만 추가.

피처(전부 lookahead 없음 — bar index ≤ i 만 사용):
  rsi=RSI14 · rvol=v[i]/mean(v[i-20..i-1]) · stretch=(c[i]-EMA20)/ATR · atrpct=ATR/c
  consec=동방향 연속봉수(부호有) · body=|c-o|/(h-l) · htf=15m EMA20vs50 추세(+1up/-1dn/0)
  cum=직전K봉 누적수익(트리거 크기) · hour=UTC시간

필터 spec: "rsi<25,rvol>2,htf_aligned" (AND). 연산 < <= > >= == . 특수:
  htf_aligned(추세가 신호방향 일치) · htf_counter(역행) · stretch_abs>X(|stretch|).

usage:
  python3 scripts/scalp_selectivity_study.py --filter "rsi<25,rvol>2" --mode meanrev
  python3 scripts/scalp_selectivity_study.py --filter "..." --holdout-symbol SOLUSDT  # OOS 심볼
  python3 scripts/scalp_selectivity_study.py --baseline   # 무필터 기준
  python3 scripts/scalp_selectivity_study.py --features-dump BTCUSDT  # 피처 분포 점검
"""
from __future__ import annotations

import argparse
import bisect
import statistics as st
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from maker_fill_simulator import Bar, load, forward_outcome, maker_fill, gen_signals
from mean_reversion_scalp_study import rsi_series

TAKER_FEE = 0.0004
MAKER_FEE = 0.0002


# ── 인디케이터 (전부 O(n), lookahead 없음) ───────────────────────────────────────

def ema_series(vals: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(vals)
    if len(vals) < period:
        return out
    k = 2.0 / (period + 1)
    e = sum(vals[:period]) / period
    out[period - 1] = e
    for i in range(period, len(vals)):
        e = vals[i] * k + e * (1 - k)
        out[i] = e
    return out


def atr_series(bars: List[Bar], period: int = 14) -> List[Optional[float]]:
    n = len(bars)
    out: List[Optional[float]] = [None] * n
    if n < period + 1:
        return out
    trs = [0.0] * n
    for i in range(1, n):
        h, l, pc = bars[i].h, bars[i].l, bars[i - 1].c
        trs[i] = max(h - l, abs(h - pc), abs(l - pc))
    a = sum(trs[1:period + 1]) / period
    out[period] = a
    for i in range(period + 1, n):
        a = (a * (period - 1) + trs[i]) / period
        out[i] = a
    return out


@dataclass
class Features:
    rsi: List[Optional[float]]
    rvol: List[Optional[float]]
    stretch: List[Optional[float]]   # (c-EMA20)/ATR  (부호: +면 EMA 위)
    atrpct: List[Optional[float]]
    consec: List[int]                # 동방향 연속(+up/-dn)
    body: List[float]
    htf: List[int]                   # 15m EMA20vs50: +1 up / -1 dn / 0
    cum: List[Optional[float]]       # 직전 K봉 누적수익


def build_features(bars: List[Bar], htf15: List[Bar], K: int) -> Features:
    n = len(bars)
    closes = [b.c for b in bars]
    vols = [b.v for b in bars]
    rsi = rsi_series(closes, 14)
    ema20 = ema_series(closes, 20)
    atr = atr_series(bars, 14)
    # rvol
    rvol: List[Optional[float]] = [None] * n
    for i in range(n):
        if i >= 20:
            avg = sum(vols[i - 20:i]) / 20.0
            rvol[i] = (vols[i] / avg) if avg > 0 else None
    # stretch, atrpct
    stretch: List[Optional[float]] = [None] * n
    atrpct: List[Optional[float]] = [None] * n
    for i in range(n):
        a, e = atr[i], ema20[i]
        if a and a > 0:
            atrpct[i] = a / closes[i] if closes[i] > 0 else None
            if e is not None:
                stretch[i] = (closes[i] - e) / a
    # consec (동방향 연속 종가변화)
    consec: List[int] = [0] * n
    for i in range(1, n):
        if closes[i] > closes[i - 1]:
            consec[i] = consec[i - 1] + 1 if consec[i - 1] > 0 else 1
        elif closes[i] < closes[i - 1]:
            consec[i] = consec[i - 1] - 1 if consec[i - 1] < 0 else -1
        else:
            consec[i] = 0
    # body
    body: List[float] = [0.0] * n
    for i in range(n):
        rng = bars[i].h - bars[i].l
        body[i] = (abs(bars[i].c - bars[i].o) / rng) if rng > 0 else 0.0
    # cum
    cum: List[Optional[float]] = [None] * n
    for i in range(K, n):
        c0 = closes[i - K]
        if c0 > 0:
            cum[i] = (closes[i] - c0) / c0
    # htf 15m trend aligned to 1m index via timestamp bisect (완료된 15m 봉만 = no lookahead)
    htf: List[int] = [0] * n
    if htf15:
        h_closes = [b.c for b in htf15]
        h_e20 = ema_series(h_closes, 20)
        h_e50 = ema_series(h_closes, 50)
        h_ts = [b.t for b in htf15]
        # 각 15m 봉의 *종료시각* = t + 15m. 그 이후의 1m 봉만 그 추세를 알 수 있음(완료봉).
        h_close_ms = [t + 15 * 60 * 1000 for t in h_ts]
        for i in range(n):
            ti = bars[i].t
            j = bisect.bisect_right(h_close_ms, ti) - 1  # 종료된 마지막 15m 봉
            if j >= 0 and h_e20[j] is not None and h_e50[j] is not None:
                htf[i] = 1 if h_e20[j] > h_e50[j] else (-1 if h_e20[j] < h_e50[j] else 0)
    return Features(rsi, rvol, stretch, atrpct, consec, body, htf, cum)


# ── 필터 spec ────────────────────────────────────────────────────────────────

_OPS: Dict[str, Callable[[float, float], bool]] = {
    "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b, ">": lambda a, b: a > b,
    "==": lambda a, b: a == b,
}


def parse_filter(spec: str) -> List[Tuple[str, str, float]]:
    """ "rsi<25,rvol>2,htf_aligned" → [(feat,op,val)]. htf_aligned/htf_counter 는 (feat,'flag',0). """
    out: List[Tuple[str, str, float]] = []
    for term in spec.split(","):
        term = term.strip()
        if not term:
            continue
        if term in ("htf_aligned", "htf_counter"):
            out.append((term, "flag", 0.0))
            continue
        for op in ("<=", ">=", "==", "<", ">"):
            if op in term:
                f, v = term.split(op, 1)
                out.append((f.strip(), op, float(v.strip())))
                break
        else:
            raise ValueError(f"bad filter term: {term}")
    return out


def passes_filter(fx: Features, i: int, side: str, terms: List[Tuple[str, str, float]]) -> bool:
    for feat, op, val in terms:
        if feat == "htf_aligned":
            want = 1 if side == "long" else -1
            if fx.htf[i] != want:
                return False
            continue
        if feat == "htf_counter":
            want = -1 if side == "long" else 1
            if fx.htf[i] != want:
                return False
            continue
        # 값 피처
        if feat == "rsi":
            x = fx.rsi[i]
        elif feat == "rvol":
            x = fx.rvol[i]
        elif feat == "stretch":
            x = fx.stretch[i]
        elif feat == "stretch_abs":
            x = abs(fx.stretch[i]) if fx.stretch[i] is not None else None
        elif feat == "atrpct":
            x = fx.atrpct[i]
        elif feat == "consec":
            x = abs(fx.consec[i])  # 크기
        elif feat == "consec_signed":
            x = float(fx.consec[i])
        elif feat == "body":
            x = fx.body[i]
        elif feat == "cum_abs":
            x = abs(fx.cum[i]) if fx.cum[i] is not None else None
        elif feat == "hour":
            x = float((bars_ref[i].t // 3600000) % 24)  # set via global per-symbol
        else:
            raise ValueError(f"unknown feature: {feat}")
        if x is None:
            return False
        if not _OPS[op](x, val):
            return False
    return True


# hour 피처용(심볼별 bars 참조) — passes_filter 안에서 전역으로 접근
bars_ref: List[Bar] = []


# ── 평가 (선택된 subset 에 maker-sim 비교) ────────────────────────────────────────

@dataclass
class Eval:
    n: int
    taker_net: float
    taker_wr: float
    maker_net_filled: float
    fill_rate: float
    maker_port: float            # per-signal (미체결=0)
    advsel_filled: float
    advsel_missed: float


def evaluate(bars: List[Bar], sig_idx: List[Tuple[int, str]], *, tp: float, sl: float,
             window: int, horizon: int, offset_bps: float, through: bool) -> Optional[Eval]:
    taker_pnls: List[float] = []
    taker_wins = 0
    maker_filled: List[float] = []
    n_fill = 0
    maker_sum = 0.0
    adv_f: List[float] = []
    adv_m: List[float] = []
    used = 0
    for i, side in sig_idx:
        p0 = bars[i].c
        if p0 <= 0:
            continue
        t_raw = forward_outcome(bars, i, side, p0, tp, sl, horizon)
        if t_raw is None:
            continue
        used += 1
        t_net = t_raw - TAKER_FEE * 2
        taker_pnls.append(t_net)
        taker_wins += 1 if t_net > 0 else 0
        limit = p0 * (1 - offset_bps / 10000.0) if side == "long" else p0 * (1 + offset_bps / 10000.0)
        f = maker_fill(bars, i, side, limit, window, through)
        m_raw = forward_outcome(bars, f, side, limit, tp, sl, horizon,
                                include_entry_bar=True) if f is not None else None
        if f is None or m_raw is None:
            maker_sum += 0.0
            adv_m.append(t_raw)
            continue
        n_fill += 1
        maker_sum += m_raw - MAKER_FEE - TAKER_FEE
        maker_filled.append(m_raw - MAKER_FEE - TAKER_FEE)
        adv_f.append(t_raw)
    if used == 0 or not taker_pnls:
        return None
    return Eval(
        n=used,
        taker_net=st.mean(taker_pnls),
        taker_wr=taker_wins / used,
        maker_net_filled=st.mean(maker_filled) if maker_filled else 0.0,
        fill_rate=n_fill / used,
        maker_port=maker_sum / used,
        advsel_filled=st.mean(adv_f) if adv_f else 0.0,
        advsel_missed=st.mean(adv_m) if adv_m else 0.0,
    )


def _fmt(label: str, e: Optional[Eval]) -> str:
    if e is None:
        return f"    {label:18s}: (no signals)"
    edge_t = "＋" if e.taker_net > 0 else "－"
    edge_m = "＋" if e.maker_port > 0 else "－"
    return (f"    {label:18s}: n={e.n:6d}  taker_net={e.taker_net*100:+.4f}%{edge_t}  "
            f"win={e.taker_wr*100:4.1f}%  | maker_port={e.maker_port*100:+.4f}%{edge_m} "
            f"fill={e.fill_rate*100:4.0f}%  advsel(f/m)={e.advsel_filled*100:+.3f}/{e.advsel_missed*100:+.3f}%")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--mode", choices=["meanrev", "momentum"], default="meanrev")
    ap.add_argument("--filter", default="", help='예 "rsi<25,rvol>2,htf_aligned"')
    ap.add_argument("--baseline", action="store_true", help="무필터 기준 동시출력")
    ap.add_argument("--K", type=int, default=10)
    ap.add_argument("--drop", type=float, default=0.01)
    ap.add_argument("--gap", type=int, default=10)
    ap.add_argument("--tp", type=float, default=0.005)
    ap.add_argument("--sl", type=float, default=0.005)
    ap.add_argument("--window", type=int, default=2)
    ap.add_argument("--horizon", type=int, default=10)
    ap.add_argument("--offset-bps", type=float, default=2.0)
    ap.add_argument("--through", action="store_true", default=True)
    ap.add_argument("--train-frac", type=float, default=0.7, help="시간분할 train 비율(앞)")
    ap.add_argument("--holdout-symbol", default="", help="이 심볼은 OOS 검증 전용(선택은 나머지로)")
    ap.add_argument("--features-dump", default="", help="심볼 지정시 신호시점 피처 분위수 출력")
    a = ap.parse_args()

    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    data: Dict[str, List[Bar]] = {}
    feats: Dict[str, Features] = {}
    for s in syms:
        b = load(s)
        if len(b) < 5000:
            continue
        data[s] = b
        feats[s] = build_features(b, load(s, "15m"), a.K)
    if not data:
        print("no data")
        return

    terms = parse_filter(a.filter) if a.filter else []

    # features-dump 모드
    if a.features_dump:
        s = a.features_dump.upper()
        if s not in data:
            print(f"{s} 미로드"); return
        global bars_ref
        bars_ref = data[s]
        fx = feats[s]
        sigs = gen_signals(data[s], a.K, a.drop, a.gap, a.mode == "momentum")
        def q(vals, p):
            vals = sorted(v for v in vals if v is not None)
            return vals[int(p * (len(vals) - 1))] if vals else float("nan")
        cols = {"rsi": fx.rsi, "rvol": fx.rvol, "stretch": fx.stretch, "atrpct": fx.atrpct}
        print(f"=== features @ {len(sigs)} signals [{s}, {a.mode}] (p10/p50/p90) ===")
        for name, arr in cols.items():
            vals = [arr[i] for i, _ in sigs]
            print(f"  {name:9s}: {q(vals,0.1):+.4f} / {q(vals,0.5):+.4f} / {q(vals,0.9):+.4f}")
        # htf 분포
        htfv = [fx.htf[i] for i, _ in sigs]
        al = sum(1 for (i, sd) in sigs if fx.htf[i] == (1 if sd == "long" else -1))
        print(f"  htf_aligned: {al}/{len(sigs)} = {al/len(sigs)*100:.0f}%  "
              f"(up{htfv.count(1)}/dn{htfv.count(-1)}/flat{htfv.count(0)})")
        return

    print(f"=== Scalp selectivity [{a.mode}] filter='{a.filter or '(none)'}' "
          f"tp/sl={a.tp*100:.2f}/{a.sl*100:.2f}% off={a.offset_bps}bps W={a.window} H={a.horizon} ===")
    print(f"  train_frac={a.train_frac}  holdout_symbol={a.holdout_symbol or '(none)'}")
    print("  ※ taker_net = 진입엣지(스칼라). maker_port = 메이커 포트(미체결=0). ＋=양수엣지\n")

    select_syms = [s for s in data if s != a.holdout_symbol.upper()]
    hold_sym = a.holdout_symbol.upper() if a.holdout_symbol.upper() in data else ""

    def run_split(sym_list: List[str], lo_frac: float, hi_frac: float,
                  use_filter: bool) -> Optional[Eval]:
        """sym_list 의 [lo_frac,hi_frac) 봉구간 신호. use_filter=필터적용."""
        global bars_ref
        agg = {"n": 0, "tk": [], "tkw": 0, "mkf": [], "nf": 0, "mksum": 0.0, "af": [], "am": []}
        for s in sym_list:
            bars = data[s]
            bars_ref = bars
            fx = feats[s]
            n = len(bars)
            i0, i1 = int(n * lo_frac), int(n * hi_frac)
            sigs = gen_signals(bars, a.K, a.drop, a.gap, a.mode == "momentum")
            sub = [(i, sd) for (i, sd) in sigs if i0 <= i < i1
                   and (not use_filter or passes_filter(fx, i, sd, terms))]
            e = evaluate(bars, sub, tp=a.tp, sl=a.sl, window=a.window,
                         horizon=a.horizon, offset_bps=a.offset_bps, through=a.through)
            if e is None:
                continue
            agg["n"] += e.n
            agg["tk"].append((e.taker_net, e.n))
            agg["mksum"] += e.maker_port * e.n
            agg["tkw"] += e.taker_wr * e.n
            agg["af"].append((e.advsel_filled, e.n))
            agg["am"].append((e.advsel_missed, e.n))
            agg["mkf"].append((e.maker_net_filled, e.n))
            agg["nf"] += e.fill_rate * e.n
        if agg["n"] == 0:
            return None
        wn = agg["n"]
        wavg = lambda lst: sum(v * w for v, w in lst) / wn if lst else 0.0
        return Eval(n=wn, taker_net=wavg(agg["tk"]), taker_wr=agg["tkw"] / wn,
                    maker_net_filled=wavg(agg["mkf"]), fill_rate=agg["nf"] / wn,
                    maker_port=agg["mksum"] / wn, advsel_filled=wavg(agg["af"]),
                    advsel_missed=wavg(agg["am"]))

    if a.baseline:
        print("  ─ BASELINE (무필터) ─")
        print(_fmt("select TRAIN", run_split(select_syms, 0.0, a.train_frac, False)))
        print(_fmt("select TEST(OOS)", run_split(select_syms, a.train_frac, 1.0, False)))
        if hold_sym:
            print(_fmt("holdout ALL(OOS)", run_split([hold_sym], 0.0, 1.0, False)))
        print()

    if terms:
        print("  ─ FILTERED ─")
        tr = run_split(select_syms, 0.0, a.train_frac, True)
        te = run_split(select_syms, a.train_frac, 1.0, True)
        print(_fmt("select TRAIN", tr))
        print(_fmt("select TEST(OOS)", te))
        if hold_sym:
            print(_fmt("holdout ALL(OOS)", run_split([hold_sym], 0.0, 1.0, True)))
        # 과적합 평결
        if tr and te:
            survives = te.taker_net > 0 and tr.taker_net > 0
            print(f"\n  평결: TRAIN taker {tr.taker_net*100:+.4f}% → TEST {te.taker_net*100:+.4f}%  "
                  f"→ {'＋OOS 생존(엣지 후보)' if survives else '－OOS 붕괴(과적합/노이즈)'}  "
                  f"(n_test={te.n})")


if __name__ == "__main__":
    main()
