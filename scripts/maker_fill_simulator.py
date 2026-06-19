"""메이커 체결률 시뮬레이터 (주인님 2026-06-08): 1m 스캘프 엣지가 *메이커 진입*에서도 살아남나.

배경: 손실의 ~75%가 fee bleed → 진입을 taker→maker(post-only)로 바꾸면 진입측 수수료 절감.
그러나 메이커는 공짜가 아니다 — **역선택(adverse selection)**: 내 매수 지정가는 가격이 *나에게
불리하게* 내려올 때만 체결되고, 내가 원하던 급등은 그냥 *미체결로 놓친다*. 즉 메이커는
"수수료↓ 대신 체결률↓ + 체결된 건 더 나쁜 건만". 이 trade-off 가 thin 1m 엣지를 살리나 죽이나.

이 스크립트의 답: 동일 신호 세트에 대해 **(A) taker 즉시진입 vs (B) maker 지정가**를
비교 — 체결률, 역선택(체결분 forward net-R), 포트폴리오 총 net-R.

체결 모델(테스트넷 호가가 얇아 무의미 → 메인넷 가격 = 2yr 캐시 1m 사용; IMP-353 철학 확장):
  메이커 BUY limit L 이 t+1..t+W 봉 안에서 체결?
    - "through"(보수, 큐 뒤): min(low) < L  (가격이 L 을 *뚫고* 내려가 내 앞 큐가 다 소진).
    - "touch" (낙관, 큐 앞): min(low) ≤ L  (가격이 L 에 *닿기만*).
  SELL 은 대칭(high vs L). offset_bps 로 L 위치 조정(0 = 터치/조인, 음수 BUY = 더 아래 딥매수).
체결가 = L(지정가). forward 출구 = 체결봉 f 부터 H봉 first-touch TP/SL(high/low, 동봉 양손절시 SL우선=보수).

⚠️ read-only·lookahead 없음(신호 close[i]만, 체결 i+1..i+W, 출구 f+1..f+H). 실거래 0(정책 §2).
maker_entry.compute_maker_entry_price(offset 0 = best_bid/ask 조인)과 정합 — offset_bps=0 이 그 케이스.

Phase2(별도 --aggtrades): 메인넷 공개 aggTrades(GET, 무인증=정책 허용)로 봉-터치 모델을
trade-level 실체결과 대조(봉 모델의 fill-rate 편향 캘리브레이션).

usage:
  python3 scripts/maker_fill_simulator.py [--symbols BTCUSDT,ETHUSDT,SOLUSDT] [--mode meanrev|momentum]
  python3 scripts/maker_fill_simulator.py --grid     # offset×window×horizon 스윕
  python3 scripts/maker_fill_simulator.py --aggtrades BTCUSDT  # Phase2 trade-level 캘리브레이션
"""
from __future__ import annotations

import argparse
import json
import statistics as st
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "backtest_cache"

# Binance USDⓈ-M 수수료(기본). maker=0.02%, taker=0.04% (VIP0, BNB 미적용).
TAKER_FEE = 0.0004
MAKER_FEE = 0.0002


@dataclass
class Bar:
    t: int
    o: float
    h: float
    l: float
    c: float
    v: float


def load(symbol: str, tf: str = "1m") -> List[Bar]:
    p = CACHE / f"{symbol}_{tf}.jsonl"
    if not p.exists():
        return []
    out: List[Bar] = []
    with open(p) as f:
        for line in f:
            if not line.strip():
                continue
            d = json.loads(line)
            out.append(Bar(int(d["t"]), float(d["o"]), float(d["h"]),
                           float(d["l"]), float(d["c"]), float(d["v"])))
    out.sort(key=lambda b: b.t)
    return out


# ── 신호 앵커 (mean_reversion_scalp_study 와 동일 이벤트 정의 — 동일신호 swap 비교) ──────

def gen_signals(bars: List[Bar], K: int, drop: float, gap: int,
                momentum: bool) -> List[Tuple[int, str]]:
    """각 봉 i 에서 직전 K봉 누적수익 cum. 급락→롱/급등→숏(meanrev) 또는 반대(momentum).
    같은 방향 gap봉 dedup. 반환 (i, side)."""
    n = len(bars)
    out: List[Tuple[int, str]] = []
    last_idx = {"long": -10**9, "short": -10**9}
    down_side, up_side = ("short", "long") if momentum else ("long", "short")
    for i in range(max(K, 20), n):
        c0 = bars[i - K].c
        if c0 <= 0:
            continue
        cum = (bars[i].c - c0) / c0
        side = None
        if cum <= -drop:
            side = down_side
        elif cum >= drop:
            side = up_side
        if side is None:
            continue
        if i - last_idx[side] < gap:
            continue
        last_idx[side] = i
        out.append((i, side))
    return out


# ── forward 출구 (first-touch TP/SL, high/low, 동봉 양손절=SL우선 보수) ──────────────

def forward_outcome(bars: List[Bar], f: int, side: str, entry: float,
                    tp: float, sl: float, horizon: int,
                    include_entry_bar: bool = False) -> Optional[float]:
    """진입봉 f, 진입가 entry first-touch TP/SL. 반환 = raw 수익 fraction(수수료 전). 범위밖 None.

    Codex S1 수정: include_entry_bar — taker 는 close[f] 진입이라 f 봉은 제외(f+1 부터, =False);
    maker 는 봉 f *intrabar* 에서 limit 체결이라 *그 봉의 잔여 same-bar SL/TP 위험*을 평가해야 함
    (=True, f 부터). 동봉 양터치=SL 우선(보수). f 봉 누락은 maker 에 낙관 편향(SL 872 vs TP 620)."""
    n = len(bars)
    start = f if include_entry_bar else f + 1
    if start >= n:
        return None
    last = min(f + horizon, n - 1)
    if last < start:
        return None
    if side == "long":
        tp_px, sl_px = entry * (1 + tp), entry * (1 - sl)
        for j in range(start, last + 1):
            lo, hi = bars[j].l, bars[j].h
            if lo <= sl_px:      # 동봉 양터치 = SL 우선(보수)
                return -sl
            if hi >= tp_px:
                return tp
        return (bars[last].c - entry) / entry
    else:  # short
        tp_px, sl_px = entry * (1 - tp), entry * (1 + sl)
        for j in range(start, last + 1):
            lo, hi = bars[j].l, bars[j].h
            if hi >= sl_px:
                return -sl
            if lo <= tp_px:
                return tp
        return (entry - bars[last].c) / entry


# ── 메이커 체결 모델 ────────────────────────────────────────────────────────────

def maker_fill(bars: List[Bar], i: int, side: str, limit: float,
               window: int, through: bool) -> Optional[int]:
    """신호봉 i 직후 i+1..i+W 에서 메이커 limit 체결봉 인덱스. 미체결 None.
    BUY: low 가 L 도달. through=True → low<L(뚫음,보수), False → low≤L(터치,낙관).
    SELL: high 가 L 도달."""
    n = len(bars)
    last = min(i + window, n - 1)
    for j in range(i + 1, last + 1):
        if side == "long":
            if (bars[j].l < limit) if through else (bars[j].l <= limit):
                return j
        else:
            if (bars[j].h > limit) if through else (bars[j].h >= limit):
                return j
    return None


@dataclass
class SimResult:
    n_signals: int
    # taker
    taker_net: float
    taker_wr: float
    # maker
    fill_rate: float
    maker_net_filled: float      # 체결분 per-trade net (maker fee)
    maker_wr_filled: float
    # 포트폴리오(동일 N 신호 기준): taker=항상진입, maker=체결분만(미체결=0)
    taker_total_per_signal: float
    maker_total_per_signal: float
    # 역선택 진단(Codex S2 수정): 모두 **taker-basis(P0 진입, i+1..i+H)** 동일좌표로 split.
    #   filled<missed 이면 메이커가 *나쁜 건만* 체결(역선택). (이전엔 filled=maker좌표 혼합 버그.)
    advsel_filled_takerbasis: float   # 체결된 신호의 taker-basis forward raw
    advsel_missed_takerbasis: float   # 미체결 신호의 taker-basis forward raw
    maker_realized_fwd: float         # (참고) 체결분 maker좌표 실현 forward raw (L 진입, f-window)


def simulate(bars: List[Bar], signals: List[Tuple[int, str]], *,
             offset_bps: float, window: int, horizon: int,
             tp: float, sl: float, through: bool,
             taker_fee: float, maker_fee: float) -> Optional[SimResult]:
    if not signals:
        return None
    taker_pnls: List[float] = []
    taker_wins = 0
    maker_filled_pnls: List[float] = []
    maker_filled_wins = 0
    n_fill = 0
    # 포트폴리오 합(동일 N 신호)
    taker_sum = 0.0
    maker_sum = 0.0  # 미체결 = 0 기여
    # 역선택 진단 — 모두 taker-basis(P0, i+1..i+H) 동일좌표로 split (Codex S2 수정).
    advsel_filled: List[float] = []   # 체결된 신호의 taker-basis forward
    advsel_missed: List[float] = []   # 미체결 신호의 taker-basis forward
    maker_realized: List[float] = []  # (참고) 체결분 maker좌표 실현 forward
    used = 0
    for i, side in signals:
        p0 = bars[i].c
        if p0 <= 0:
            continue
        # taker: close[i] 진입 → 봉 i 제외(i+1 부터). include_entry_bar=False(기본).
        t_raw = forward_outcome(bars, i, side, p0, tp, sl, horizon)
        if t_raw is None:
            continue
        used += 1
        t_net = t_raw - taker_fee * 2  # 왕복 taker
        taker_pnls.append(t_net)
        taker_wins += 1 if t_net > 0 else 0
        taker_sum += t_net

        # maker: limit L = P0×(1±offset). BUY offset≥0 → 아래(체결 어렵게), SELL → 위.
        if side == "long":
            limit = p0 * (1 - offset_bps / 10000.0)
        else:
            limit = p0 * (1 + offset_bps / 10000.0)
        f = maker_fill(bars, i, side, limit, window, through)
        # maker 출구: 체결봉 f *intrabar* 진입 → 봉 f 의 same-bar 위험 포함(Codex S1, include_entry_bar=True).
        m_raw = forward_outcome(bars, f, side, limit, tp, sl, horizon,
                                include_entry_bar=True) if f is not None else None
        if f is None or m_raw is None:
            maker_sum += 0.0          # 미체결/범위밖 = 포지션 없음
            advsel_missed.append(t_raw)
            continue
        n_fill += 1
        # 진입 maker(0.02%) + 출구 taker(0.04%) — TP/SL market 청산은 보통 taker.
        m_net = m_raw - maker_fee - taker_fee
        maker_filled_pnls.append(m_net)
        maker_filled_wins += 1 if m_net > 0 else 0
        maker_sum += m_net
        advsel_filled.append(t_raw)   # 동일 taker-basis 로 역선택 split
        maker_realized.append(m_raw)

    if used == 0 or not taker_pnls:
        return None
    fr = n_fill / used
    return SimResult(
        n_signals=used,
        taker_net=st.mean(taker_pnls),
        taker_wr=taker_wins / used,
        fill_rate=fr,
        maker_net_filled=st.mean(maker_filled_pnls) if maker_filled_pnls else 0.0,
        maker_wr_filled=(maker_filled_wins / n_fill) if n_fill else 0.0,
        taker_total_per_signal=taker_sum / used,
        maker_total_per_signal=maker_sum / used,
        advsel_filled_takerbasis=st.mean(advsel_filled) if advsel_filled else 0.0,
        advsel_missed_takerbasis=st.mean(advsel_missed) if advsel_missed else 0.0,
        maker_realized_fwd=st.mean(maker_realized) if maker_realized else 0.0,
    )


def _print_result(label: str, r: SimResult) -> None:
    print(f"\n  [{label}] n_signals={r.n_signals}")
    print(f"    TAKER : net={r.taker_net*100:+.4f}%/tr  win={r.taker_wr*100:4.1f}%  "
          f"port(per-signal)={r.taker_total_per_signal*100:+.4f}%")
    print(f"    MAKER : fill={r.fill_rate*100:4.1f}%  net|filled={r.maker_net_filled*100:+.4f}%/tr  "
          f"win|filled={r.maker_wr_filled*100:4.1f}%  port(per-signal)={r.maker_total_per_signal*100:+.4f}%")
    delta = (r.maker_total_per_signal - r.taker_total_per_signal) * 100
    verdict = "＋maker 우위" if delta > 0 else "－taker 우위(역선택>수수료절감)"
    print(f"    Δport = {delta:+.4f}%/signal  → {verdict}")
    print(f"    역선택(taker-basis split, 수수료前): filled={r.advsel_filled_takerbasis*100:+.4f}%  "
          f"missed={r.advsel_missed_takerbasis*100:+.4f}%  "
          f"({'역선택 有(missed>filled: 좋은건 놓침)' if r.advsel_missed_takerbasis > r.advsel_filled_takerbasis else '역선택 無'})")
    print(f"    (참고) maker 실현 forward(L진입)={r.maker_realized_fwd*100:+.4f}%")


# ── Phase 2: 메인넷 aggTrades trade-level 캘리브레이션 ────────────────────────────

def calibrate_aggtrades(symbol: str, n_anchors: int = 40, window_sec: int = 120,
                        offset_bps: float = 2.0) -> None:
    """봉-터치 모델 vs trade-level 실체결 대조. 메인넷 공개 aggTrades(GET, 무인증=정책 §2 허용).

    최근 구간 aggTrades 를 fetch → 분단위 OHLC 재구성(봉 모델) + trade-level 체결 둘 다 계산 →
    봉 모델 fill-rate 편향 측정. 소표본 캘리브레이션(주 검증은 Phase1 2yr 봉)."""
    import urllib.request

    # ⚠️ POLICY BOUNDARY (CLAUDE.md §2, 주인님 판정 2026-06-08): 메인넷 *공개·무인증·무서명 GET
    # 마켓데이터*(aggTrades)는 허용 — read-only 가격 소스. /order·/account·API-key·HMAC 아님.
    # 실거래 발주 경로 아님(주문 0). 선례: engine/observe/scanner/taker_flow_client.py(공개 klines GET).
    base = "https://fapi.binance.com/fapi/v1/aggTrades"  # public GET, no-auth (allowed marketdata)

    def fetch(start_ms: int, end_ms: int) -> List[dict]:
        out: List[dict] = []
        cur = start_ms
        for _ in range(260):  # 안전 상한(고빈도 BTC 도 ~3h 커버)
            url = f"{base}?symbol={symbol}&startTime={cur}&endTime={min(cur+59*60*1000, end_ms)}&limit=1000"
            try:
                with urllib.request.urlopen(url, timeout=15) as resp:
                    chunk = json.load(resp)
            except Exception as e:
                print(f"    fetch fail @ {cur}: {type(e).__name__} {e}")
                break
            if not chunk:
                cur = min(cur + 59 * 60 * 1000, end_ms) + 1
                if cur >= end_ms:
                    break
                continue
            out.extend(chunk)
            last_t = int(chunk[-1]["T"])
            if last_t >= end_ms or len(chunk) < 1000:
                # 시간 진행
                cur = last_t + 1
                if cur >= end_ms:
                    break
            else:
                cur = last_t + 1
        return out

    # 최근 ~3시간(서버 now 추정 = 마지막 aggTrade T)
    try:
        with urllib.request.urlopen(f"{base}?symbol={symbol}&limit=1", timeout=15) as resp:
            now_ms = int(json.load(resp)[0]["T"])
    except Exception as e:
        print(f"  now fetch fail: {e}")
        return
    span_ms = 3 * 60 * 60 * 1000
    start_ms = now_ms - span_ms
    print(f"=== Phase2 aggTrades 캘리브레이션 [{symbol}] 최근 3h "
          f"({start_ms}~{now_ms}) offset={offset_bps}bps W={window_sec}s ===")
    trades = fetch(start_ms, now_ms)
    if len(trades) < 5000:
        print(f"  trades={len(trades)} 부족 — 캘리브레이션 skip")
        return
    # 정렬 + 파싱
    tr = sorted(({"T": int(t["T"]), "p": float(t["p"]), "m": bool(t["m"])} for t in trades),
                key=lambda x: x["T"])
    print(f"  fetched {len(tr)} aggTrades, span={(tr[-1]['T']-tr[0]['T'])/3600000:.2f}h")

    # 분봉 OHLC 재구성
    minute: Dict[int, List[float]] = {}
    for t in tr:
        m = t["T"] // 60000
        if m not in minute:
            minute[m] = [t["p"], t["p"], t["p"], t["p"]]  # o,h,l,c
        else:
            mm = minute[m]
            mm[1] = max(mm[1], t["p"])
            mm[2] = min(mm[2], t["p"])
            mm[3] = t["p"]
    mins = sorted(minute.keys())

    # trade-level 체결: 분 경계 close 를 신호 P0 로, L=P0(1±offset). 이후 window_sec 내 trade 가
    # L 을 통과(BUY: trade price < L)하면 체결. 봉 모델: 다음 분들의 low<L.
    bar_fills = 0
    trade_fills = 0
    anchors = 0
    # trade 인덱스(시간순) 빠른 스캔
    T = [t["T"] for t in tr]
    P = [t["p"] for t in tr]
    import bisect
    for k in range(20, len(mins) - 3):
        if anchors >= n_anchors:
            break
        m = mins[k]
        # 신호 side: 직전 5분 누적 부호 → meanrev(급락→롱)
        if k < 5:
            continue
        c_now = minute[m][3]
        c_prev = minute[mins[k - 5]][3]
        if c_prev <= 0:
            continue
        cum = (c_now - c_prev) / c_prev
        if abs(cum) < 0.001:
            continue
        side = "long" if cum < 0 else "short"  # meanrev
        p0 = c_now
        anchors += 1
        if side == "long":
            limit = p0 * (1 - offset_bps / 10000.0)
        else:
            limit = p0 * (1 + offset_bps / 10000.0)
        # trade-level: 분 m 끝(=(m+1)*60000) 부터 window_sec
        t_start = (m + 1) * 60000
        t_end = t_start + window_sec * 1000
        lo = bisect.bisect_left(T, t_start)
        hi = bisect.bisect_right(T, t_end)
        filled_trade = False
        for ti in range(lo, hi):
            if side == "long" and P[ti] < limit:
                filled_trade = True
                break
            if side == "short" and P[ti] > limit:
                filled_trade = True
                break
        if filled_trade:
            trade_fills += 1
        # 봉 모델: 다음 (window_sec/60) 분 low<L / high>L
        wbars = max(1, window_sec // 60)
        filled_bar = False
        for kk in range(k + 1, min(k + 1 + wbars, len(mins))):
            mm = minute[mins[kk]]
            if side == "long" and mm[2] < limit:
                filled_bar = True
                break
            if side == "short" and mm[1] > limit:
                filled_bar = True
                break
        if filled_bar:
            bar_fills += 1
    if anchors == 0:
        print("  no anchors")
        return
    print(f"  anchors={anchors}  trade-level fill={trade_fills/anchors*100:.1f}%  "
          f"bar-model fill={bar_fills/anchors*100:.1f}%")
    print(f"  → 봉 모델 편향 = {(bar_fills-trade_fills)/anchors*100:+.1f}%p "
          f"({'봉이 과대' if bar_fills>trade_fills else '봉이 과소' if bar_fills<trade_fills else '일치'} 추정 — "
          f"봉 low<L 는 분내 어디서든, trade-level 은 시간순 → 통상 봉이 fill 과대평가)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--mode", choices=["meanrev", "momentum"], default="meanrev")
    ap.add_argument("--K", type=int, default=10)
    ap.add_argument("--drop", type=float, default=0.01)
    ap.add_argument("--gap", type=int, default=10)
    ap.add_argument("--tp", type=float, default=0.005)
    ap.add_argument("--sl", type=float, default=0.005)
    ap.add_argument("--offset-bps", type=float, default=0.0, help="L 위치(0=터치/조인, +면 BUY아래/SELL위 보수)")
    ap.add_argument("--window", type=int, default=2, help="메이커 TTL 봉수(1m)")
    ap.add_argument("--horizon", type=int, default=10)
    ap.add_argument("--through", action="store_true", help="체결모델 보수(low<L 뚫음). 미지정=터치(low≤L)")
    ap.add_argument("--taker-fee", type=float, default=TAKER_FEE)
    ap.add_argument("--maker-fee", type=float, default=MAKER_FEE)
    ap.add_argument("--grid", action="store_true")
    ap.add_argument("--aggtrades", default="", help="Phase2: 심볼 지정시 메인넷 aggTrades 캘리브레이션")
    a = ap.parse_args()

    if a.aggtrades:
        calibrate_aggtrades(a.aggtrades.strip().upper(), offset_bps=max(0.5, a.offset_bps))
        return

    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    data = {s: load(s) for s in syms}
    data = {s: b for s, b in data.items() if len(b) > 1000}
    if not data:
        print(f"no 1m data for {syms}")
        return
    cov = {s: f"{len(b)}봉(~{len(b)/1440:.0f}일)" for s, b in data.items()}
    print(f"=== Maker fill simulator [1m, mode={a.mode}] taker_fee={a.taker_fee*100:.3f}% "
          f"maker_fee={a.maker_fee*100:.3f}% ===")
    print(f"  coverage: {cov}")

    sigs = {s: gen_signals(bars, a.K, a.drop, a.gap, a.mode == "momentum")
            for s, bars in data.items()}

    if not a.grid:
        fill_label = "through(보수)" if a.through else "touch(낙관)"
        print(f"\n--- offset={a.offset_bps}bps  W={a.window}봉  H={a.horizon}  "
              f"tp/sl={a.tp*100:.2f}/{a.sl*100:.2f}%  fill={fill_label} ---")
        for s, bars in data.items():
            r = simulate(bars, sigs[s], offset_bps=a.offset_bps, window=a.window,
                         horizon=a.horizon, tp=a.tp, sl=a.sl, through=a.through,
                         taker_fee=a.taker_fee, maker_fee=a.maker_fee)
            if r is None:
                print(f"  {s}: no result")
                continue
            _print_result(s, r)
        return

    # GRID: offset × window × horizon × fill-model — Δport(메이커−테이커) 스윕
    print("\n--- GRID: offset×W×H×fill — Δport(per-signal) + fill-rate ---")
    grid_off = [0.0, 1.0, 2.0, 5.0]
    grid_w = [1, 2, 3]
    grid_h = [5, 10, 20]
    rows = []
    for off in grid_off:
        for w in grid_w:
            for h in grid_h:
                for through in (False, True):
                    tot_taker = 0.0
                    tot_maker = 0.0
                    tot_n = 0
                    fr_num = 0
                    for s, bars in data.items():
                        r = simulate(bars, sigs[s], offset_bps=off, window=w, horizon=h,
                                     tp=a.tp, sl=a.sl, through=through,
                                     taker_fee=a.taker_fee, maker_fee=a.maker_fee)
                        if r is None:
                            continue
                        tot_taker += r.taker_total_per_signal * r.n_signals
                        tot_maker += r.maker_total_per_signal * r.n_signals
                        fr_num += r.fill_rate * r.n_signals
                        tot_n += r.n_signals
                    if tot_n < 200:
                        continue
                    dport = (tot_maker - tot_taker) / tot_n
                    fr = fr_num / tot_n
                    rows.append((dport, fr, off, w, h, through, tot_n))
    rows.sort(reverse=True)
    print("  Δport/sig | fill | off  | W | H  | model    | n")
    for dport, fr, off, w, h, through, n in rows[:24]:
        print(f"  {dport*100:+.4f}% | {fr*100:4.1f}% | {off:4.1f} | {w} | {h:2d} | "
              f"{'through' if through else 'touch  '} | {n}")


if __name__ == "__main__":
    main()
