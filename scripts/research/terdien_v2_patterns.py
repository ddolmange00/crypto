"""TERDIEN V2 패턴 특성 (2026-10-25, 정민님 "다이버전스, 추세선, 차트 패턴, 여러 지표 조합 … 평균 이상 변화가 나오기 직전
어떤 데이터가 어떻게 변했는지"). 한 시간봉 프레임(o, h, l, c, v + 그 봉 테이커 매수량 tb)에서 봉마다 그 봉 마감까지 알 수
있는 값만 만든다.

스윙 고점·저점(피벗) = 좌우 K봉보다 높은/낮은 봉. 오른쪽 K봉이 지나야 확정되므로 **확정 시점(i + K)부터만** 쓴다 —
피벗을 그 봉 자리에서 쓰면 미래 K봉을 보는 선행이 된다. 아래 모든 패턴 특성은 확정된 피벗만으로 계산한다.

  다이버전스: 확정된 마지막 두 스윙 고점이 가격은 높아졌는데 RSI(또는 MACD 히스토그램·CVD 누적)는 낮아짐 = 약세(−1),
    두 스윙 저점이 가격은 낮아졌는데 지표는 높아짐 = 강세(+1). 확정 후 DIV_LIVE 봉 동안 유효, 그 뒤 0.
  추세선: 마지막 두 확정 스윙 고점을 잇는 선(내려가는 저항) 위로 종가 돌파 = +1, 마지막 두 스윙 저점 선(올라가는 지지)
    아래로 이탈 = −1(돌파 봉에서만). 선까지의 거리(ATR)도.
  구조: 마지막 확정 스윙 고점 위 종가 = 상방 구조 돌파(BOS +1), 마지막 스윙 저점 아래 = −1. 직전 구조(고점·저점이 둘 다
    높아짐 = 상승 구조 +1, 둘 다 낮아짐 −1)와 반대로 깨면 추세 전환(CHoCH).
  쌍봉/쌍바닥: 마지막 두 스윙 고점이 0.5 ATR 안 + 그 사이 저점(넥라인) 아래 종가 = −1, 쌍바닥 넥라인 위 = +1.
  삼각 수렴: 고점은 낮아지고 저점은 높아지는 중(두 쌍 모두) = 1, 수렴 폭(마지막 고점 − 저점, ATR).
  깃발: 직전 IMP 봉 안 충격(|수익| ≥ 3 ATR) 뒤 FLAG 봉 동안 범위 ≤ 3 ATR 횡보 = 충격 방향 부호.
  스퀴즈: 볼린저(20, 2σ)가 켈트너(20, 1.5 ATR) 안 = 1, 풀린 첫 봉 = 2. 연속 스퀴즈 봉 수.
  지표: MACD 히스토그램·교차, 스토캐스틱 %K, ADX 기울기, OBV 20봉 기울기 대 가격 기울기 부호 불일치.
모든 수치 상수 = 업계 통상값(RSI 14, MACD 12/26/9, 볼린저 20·2σ, 켈트너 20·1.5, 스토캐스틱 14) # unverified initial
"""
import numpy as np
from numba import njit

K = 3  # 피벗 좌우 봉 수
DIV_LIVE = 6  # 다이버전스 유효 봉 수
IMP, FLAG = 6, 8


@njit(cache=True)
def confirmed_pivots(h, l, k):
    """(is_ph, is_pl) 를 '확정 시점' 인덱스에 표시: 봉 j 가 피벗이면 j + k 에서 True, 값은 별도 배열(피벗 봉 위치 j)."""
    n = len(h); ph_at = np.full(n, -1, np.int64); pl_at = np.full(n, -1, np.int64)
    for j in range(k, n - k):
        hi = True; lo = True
        for q in range(1, k + 1):
            if h[j - q] >= h[j] or h[j + q] > h[j]:
                hi = False
            if l[j - q] <= l[j] or l[j + q] < l[j]:
                lo = False
        if hi:
            ph_at[j + k] = j
        if lo:
            pl_at[j + k] = j
    return ph_at, pl_at


@njit(cache=True)
def pattern_core(o, h, l, c, atr, rsi, mh, cvd, ph_at, pl_at, div_live):
    n = len(c)
    out = np.full((n, 16), np.nan)
    p1h = -1; p2h = -1; p1l = -1; p2l = -1  # 마지막(2)·그 전(1) 확정 피벗 봉 위치
    div_r = 0.0; div_m = 0.0; div_c = 0.0; age_r = 999; age_m = 999; age_c = 999
    struct = 0.0
    for i in range(n):
        if ph_at[i] >= 0:
            p1h = p2h; p2h = ph_at[i]
            if p1h >= 0 and h[p2h] > h[p1h]:
                if rsi[p2h] < rsi[p1h]:
                    div_r = -1.0; age_r = 0
                if mh[p2h] < mh[p1h]:
                    div_m = -1.0; age_m = 0
                if cvd[p2h] < cvd[p1h]:
                    div_c = -1.0; age_c = 0
        if pl_at[i] >= 0:
            p1l = p2l; p2l = pl_at[i]
            if p1l >= 0 and l[p2l] < l[p1l]:
                if rsi[p2l] > rsi[p1l]:
                    div_r = 1.0; age_r = 0
                if mh[p2l] > mh[p1l]:
                    div_m = 1.0; age_m = 0
                if cvd[p2l] > cvd[p1l]:
                    div_c = 1.0; age_c = 0
        a = atr[i]
        if not (a > 0):
            continue
        out[i, 0] = div_r if age_r <= div_live else 0.0
        out[i, 1] = div_m if age_m <= div_live else 0.0
        out[i, 2] = div_c if age_c <= div_live else 0.0
        age_r += 1; age_m += 1; age_c += 1
        # 구조
        if p1h >= 0 and p1l >= 0 and p2h >= 0 and p2l >= 0:
            if h[p2h] > h[p1h] and l[p2l] > l[p1l]:
                struct = 1.0
            elif h[p2h] < h[p1h] and l[p2l] < l[p1l]:
                struct = -1.0
            else:
                struct = 0.0
        out[i, 3] = struct
        bos = 0.0
        if p2h >= 0 and c[i] > h[p2h] and (i == 0 or c[i - 1] <= h[p2h]):
            bos = 1.0
        if p2l >= 0 and c[i] < l[p2l] and (i == 0 or c[i - 1] >= l[p2l]):
            bos = -1.0
        out[i, 4] = bos
        out[i, 5] = 1.0 if (bos != 0 and struct != 0 and bos != struct) else 0.0  # CHoCH
        if p2h >= 0:
            out[i, 6] = (c[i] - h[p2h]) / a
        if p2l >= 0:
            out[i, 7] = (c[i] - l[p2l]) / a
        # 추세선(두 확정 고점·저점을 잇는 선의 현재 값)
        tl = 0.0
        if p1h >= 0 and p2h > p1h and h[p2h] < h[p1h]:
            line = h[p2h] + (h[p2h] - h[p1h]) / (p2h - p1h) * (i - p2h)
            out[i, 8] = (c[i] - line) / a
            prev = h[p2h] + (h[p2h] - h[p1h]) / (p2h - p1h) * (i - 1 - p2h)
            if c[i] > line and i > 0 and c[i - 1] <= prev:
                tl = 1.0
        if p1l >= 0 and p2l > p1l and l[p2l] > l[p1l]:
            line = l[p2l] + (l[p2l] - l[p1l]) / (p2l - p1l) * (i - p2l)
            out[i, 9] = (c[i] - line) / a
            prev = l[p2l] + (l[p2l] - l[p1l]) / (p2l - p1l) * (i - 1 - p2l)
            if c[i] < line and i > 0 and c[i - 1] >= prev:
                tl = -1.0
        out[i, 10] = tl
        # 쌍봉·쌍바닥(넥라인 = 두 피벗 사이 최저/최고)
        dbl = 0.0
        if p1h >= 0 and p2h > p1h and abs(h[p2h] - h[p1h]) <= 0.5 * a:
            neck = l[p1h]
            for q in range(p1h, p2h + 1):
                if l[q] < neck:
                    neck = l[q]
            if c[i] < neck and i > 0 and c[i - 1] >= neck and i - p2h <= 20:
                dbl = -1.0
        if p1l >= 0 and p2l > p1l and abs(l[p2l] - l[p1l]) <= 0.5 * a:
            neck = h[p1l]
            for q in range(p1l, p2l + 1):
                if h[q] > neck:
                    neck = h[q]
            if c[i] > neck and i > 0 and c[i - 1] <= neck and i - p2l <= 20:
                dbl = 1.0
        out[i, 11] = dbl
        # 삼각 수렴
        if p1h >= 0 and p1l >= 0 and p2h >= 0 and p2l >= 0:
            out[i, 12] = 1.0 if (h[p2h] < h[p1h] and l[p2l] > l[p1l]) else 0.0
            out[i, 13] = (h[p2h] - l[p2l]) / a
        # 깃발
        fl = 0.0
        if i >= IMP + FLAG:
            imp = (c[i - FLAG] - c[i - FLAG - IMP]) / a
            hi_ = -1e18; lo_ = 1e18
            for q in range(i - FLAG + 1, i + 1):
                if h[q] > hi_:
                    hi_ = h[q]
                if l[q] < lo_:
                    lo_ = l[q]
            if abs(imp) >= 3.0 and (hi_ - lo_) <= 3.0 * a:
                fl = 1.0 if imp > 0 else -1.0
        out[i, 14] = fl
    return out


NAMES = ["div_rsi", "div_macd", "div_cvd", "struct", "bos", "choch", "d_swh", "d_swl", "tl_res", "tl_sup", "tl_brk", "dbl",
         "tri", "tri_w", "flag"]


def ema(x, n):
    out = np.empty_like(x); out[0] = x[0]; a = 2 / (n + 1)
    for i in range(1, len(x)):
        out[i] = out[i - 1] + a * (x[i] - out[i - 1])
    return out


def pattern_block(o, h, l, c, v, tb, atr, rsi, pre):
    """특성 dict(접두어 pre). tb = 그 봉 테이커 매수량(없으면 None → CVD 다이버전스 NaN)."""
    macd = ema(c, 12) - ema(c, 26); mh = macd - ema(macd, 9)
    cvd = np.cumsum(2 * tb - v) if tb is not None else np.zeros_like(c)
    ph_at, pl_at = confirmed_pivots(h, l, K)
    core = pattern_core(o, h, l, c, atr, rsi, mh, cvd, ph_at, pl_at, DIV_LIVE)
    out = {f"{pre}_{nm}": core[:, j] for j, nm in enumerate(NAMES)}
    if tb is None:
        out[f"{pre}_div_cvd"][:] = np.nan
    # 스퀴즈(볼린저 ⊂ 켈트너)
    import polars as pl
    s = pl.Series(c)
    mid = s.rolling_mean(20).to_numpy(); sd = s.rolling_std(20).to_numpy()
    sq = ((mid + 2 * sd) < (mid + 1.5 * atr)) & ((mid - 2 * sd) > (mid - 1.5 * atr))
    sq_prev = np.concatenate([[False], sq[:-1]])
    run = np.zeros(len(c))
    for i in range(1, len(c)):
        run[i] = run[i - 1] + 1 if sq[i] else 0
    out[f"{pre}_sqz"] = np.where(sq, 1.0, np.where(sq_prev, 2.0, 0.0))
    out[f"{pre}_sqz_run"] = run
    # MACD·스토캐스틱·OBV
    out[f"{pre}_macd_h"] = mh / np.maximum(atr, 1e-12)
    out[f"{pre}_macd_x"] = np.sign(mh) - np.sign(np.concatenate([[0.0], mh[:-1]]))
    lo14 = pl.Series(l).rolling_min(14).to_numpy(); hi14 = pl.Series(h).rolling_max(14).to_numpy()
    out[f"{pre}_stoch"] = (c - lo14) / np.maximum(hi14 - lo14, 1e-12)
    obv = np.cumsum(np.sign(np.diff(c, prepend=c[0])) * v)
    d_obv = obv - np.concatenate([np.full(20, np.nan), obv[:-20]]); d_px = c - np.concatenate([np.full(20, np.nan), c[:-20]])
    out[f"{pre}_obv_div"] = np.where(np.isfinite(d_obv) & np.isfinite(d_px), np.sign(d_obv) - np.sign(d_px), np.nan) / 2
    vol = pl.Series(v)
    out[f"{pre}_vdry"] = (vol.rolling_mean(5) / vol.rolling_mean(50)).to_numpy()  # 거래량 고갈(낮을수록 마름)
    return out
