"""BASE 진입 자리의 '반대편 상위 TF 레벨까지 여유' 검증 (2026-10-26, 정민님 "일봉 지지에서 숏을 쳐 잡네").
트레이더 사전 규칙(측정 전 고정, 숫자 튜닝 없음): 숏이면 진입가 아래 가장 가까운 지지, 롱이면 위 가장 가까운 저항까지 거리를
R(= BASE 손절 2 ATR)로 잰다. 레벨 = 확정 스윙 피벗(좌우 3봉 프랙탈, 오른쪽 3봉이 닫힌 뒤부터 사용) — 일봉(직전 365일)·4시간봉(직전 60일).
판정 문(사전 등록): 여유 < 1R 거래를 빼면 남은 거래의 비용 후 평균 R 이 전체보다 높고, 뺀 묶음의 평균이 남은 묶음보다 낮다 —
개발 창과 최근 창 둘 다 같은 방향일 때만 엔진 문으로 채택. 구간 표(<1R · 1~3R · ≥3R)는 설명용.
표본 = 레이크가 있는 BTC·ETH·SOL·XRP 의 모든 48봉 돌파(롱은 일봉 EMA50 위만 — 엔진 규칙), 지속 모델 순위 필터 없음(모델 패널 삭제 —
위치 효과를 돌파 모집단 전체에서 본다). 청산 = 엔진 BASE 그대로(손절 2 ATR · +1R 뒤 4 ATR 추적 · 목표 20 ATR · 16일), 종목당 한 거래씩.
비용 = 엔진 cost_round_trip 0.18 %. 사용: py -3.12 scripts/research/terdien_v2_room.py
"""
import os
import sys

import numpy as np
import polars as pl

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "ops"))
import edge_scan as E  # noqa: E402
import terdien_v2_panel as P  # noqa: E402
from crypto_terdien_v2 import walk  # noqa: E402  — 엔진 체결 규칙 그대로

SYMS = ["BTC", "ETH", "SOL", "XRP"]
SEGS = {"dev": P.SEGS["dev"], "recent": P.SEGS["recent"]}
SL, TP, TRAIL, CUT, MAX_H, COST = 2.0, 20.0, 4.0, 1.0, 384, 0.0018
MIN = 60 * 10**6


def pivots(h, l, close_t, k=3):
    """확정 피벗: i 가 좌우 k 봉 최고/최저, 사용 가능 시각 = i+k 봉 마감."""
    n = len(h); ph, pl_ = [], []
    for i in range(k, n - k):
        if h[i] == h[i - k:i + k + 1].max():
            ph.append((close_t[i + k], h[i]))
        if l[i] == l[i - k:i + k + 1].min():
            pl_.append((close_t[i + k], l[i]))
    return np.array(ph).reshape(-1, 2), np.array(pl_).reshape(-1, 2)


def room(t, px, long, lv_hi, lv_lo, look_us):
    """t 시점에 확정·직전 look_us 안의 반대편 레벨 중 가장 가까운 것까지 거리(가격). 없으면 inf."""
    src = lv_hi if long else lv_lo
    if not len(src):
        return np.inf
    m = (src[:, 0] <= t) & (src[:, 0] >= t - look_us)
    v = src[m, 1]
    v = v[v > px] if long else v[v < px]
    return float(abs(v.min() - px) if long else abs(px - v.max())) if len(v) else np.inf


def run_seg(seg):
    E.START, E.END = SEGS[seg]
    E.WARMUP_DAYS = 60 if seg == "dev" else 400
    rows = []
    for s in SYMS:
        m1 = E.load_1m(s)
        mt = m1["t"].to_numpy(); mo, mh, ml, mc = (m1[x].to_numpy() for x in ("o", "h", "l", "c"))
        b = P.resample(m1, 240); d1 = P.resample(m1, 1440)
        c, h, l, ct = (b[x].to_numpy() for x in ("c", "h", "l", "close_t"))
        atr = E.wilder_atr(b, 14)
        dc = d1["c"].to_numpy(); datr = E.wilder_atr(d1, 14); de50 = E.ema(dc, 50); dct = d1["close_t"].to_numpy()
        j = np.searchsorted(dct, ct, side="right") - 1
        d1_e50 = np.where(j >= 0, (dc[np.clip(j, 0, None)] - de50[np.clip(j, 0, None)]) / np.maximum(datr[np.clip(j, 0, None)], 1e-12), np.nan)
        hh = pl.Series(h).shift(1).rolling_max(48).to_numpy(); ll = pl.Series(l).shift(1).rolling_min(48).to_numpy()
        brk = np.where(c > hh, 1, np.where(c < ll, -1, 0))
        dph, dpl = pivots(d1["h"].to_numpy(), d1["l"].to_numpy(), dct)
        hph, hpl = pivots(h, l, ct)
        t0 = int(np.datetime64(SEGS[seg][0], "us").astype(np.int64)); busy = 0
        for k in np.nonzero(brk)[0]:
            L = brk[k] > 0
            if ct[k] < t0 or ct[k] < busy or not atr[k] > 0 or (L and not d1_e50[k] > 0):
                continue
            i = int(np.searchsorted(mt, ct[k]))
            if i >= len(mt) - 2:
                continue
            e = float(mo[i]); d = 1.0 if L else -1.0; a = float(atr[k])
            end = min(i + MAX_H * 60, len(mt))
            w, x_, xi, _ = walk(mh, ml, mc, i, e, d, SL * a, TP * a, a, TRAIL, CUT, end)
            busy = int(mt[xi])
            if w == 0 and end == len(mt) and end < i + MAX_H * 60:
                continue  # 창 끝에서 안 닫힌 거래는 뺀다
            r = ((x_ - e) / e * d - COST) / (SL * a / e)
            rd = room(ct[k], e, L, dph, dpl, 365 * 1440 * MIN)
            rh = room(ct[k], e, L, hph, hpl, 60 * 1440 * MIN)
            rows.append(dict(seg=seg, sym=s, t=int(ct[k]), long=L, r=float(r), room_d1=rd / (SL * a), room_h4=rh / (SL * a),
                             room=min(rd, rh) / (SL * a)))
        print(seg, s, len(rows), flush=True)
    return pl.DataFrame(rows)


def stats(x):
    n = x.height
    if n < 2:
        return f"{n:>4}건"
    m, sd = x["r"].mean(), x["r"].std()
    return f"{n:>4}건 평균 {m:+.3f}R t {m / (sd / np.sqrt(n)):+.2f} 승률 {(x['r'] > 0).mean():.0%}"


if __name__ == "__main__":
    out = []
    for seg in SEGS:
        df = run_seg(seg); out.append(df)
        print(f"\n== {seg} ==")
        print("전체        ", stats(df))
        for name, col in (("일봉·4H 합", "room"), ("일봉만", "room_d1"), ("4H만", "room_h4")):
            print(f"-- {name}")
            print("  여유 <1R  ", stats(df.filter(pl.col(col) < 1)))
            print("  여유 1~3R ", stats(df.filter((pl.col(col) >= 1) & (pl.col(col) < 3))))
            print("  여유 ≥3R  ", stats(df.filter(pl.col(col) >= 3)))
            print("  문 통과(≥1R)", stats(df.filter(pl.col(col) >= 1)))
        for L, nm in ((True, "롱"), (False, "숏")):
            x = df.filter(pl.col("long") == L)
            print(f"-- {nm}: 전체 {stats(x)} | <1R {stats(x.filter(pl.col('room') < 1))} | ≥1R {stats(x.filter(pl.col('room') >= 1))}")
    pl.concat(out).write_parquet(os.path.join(ROOT, "data", "research_v3", "terdien_v2", "room_test.parquet"))
