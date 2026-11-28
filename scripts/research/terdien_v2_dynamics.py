"""TERDIEN V2 변화 특성 (2026-10-25, 정민님 "그 순간의 수치 그 자체만으로는 의미가 없다. 어느 기간 동안의 등락율, 패턴,
그런 게 중요하다 — 변화율 같은 걸 같이 넣어서 학습"). 기준 봉 패널(종목 하나, 시간순, 등간격)의 원천 열에서 '기간 동안 어떻게
변했나'만 만든다. 모든 값은 그 봉 마감까지의 과거 행만 쓴다(shift·rolling 은 뒤로만).

원천(raw, 학습에는 직접 넣지 않음): px(종가) · vol(기준 봉 거래량) · tbr(기준 봉 테이커 매수 비율) · oi · fund · top_ls · g_ls ·
  dvol · atrp(ATR/가격) · bbw(볼린저 폭) · rsi · btc(BTC 종가).
만드는 것(접두어 dy_):
  변화      chg_<src>_<w>   w 봉 동안 변화(가격류 = 로그 수익을 ATR% 로 나눔, 양수 원천 = 로그 변화, 비율·지표 = 차이)
  가속      acc_<src>_<w>   이번 w 봉 변화 − 직전 w 봉 변화
  이례성    z_<src>_<w>     w 봉 변화의 자기 과거(ZWIN 봉) 분포 z
  기울기    slope_<src>_<w> w 봉 선형 회귀 기울기(원천 표준편차 단위)
  상대 위치 rk_<src>_<w>    현재 값의 직전 w 봉 안 순위(0~1)
  연속      streak_<src>    같은 부호 변화가 이어진 봉 수(부호 포함)
  관계      rel_px_oi_<w> 등 가격 변화 부호 × 상대 원천 변화 부호(+1 같은 방향, −1 엇갈림) · 크기 곱
  모양      sh_ret_<k> · sh_vol_<k> · sh_tbr_<k>  k 봉 전 그 봉 하나의 등락(ATR)·거래량 z·테이커 비율(최근 SHAPE 봉)
수치 상수(창 길이) = 4H 기준 4시간~1주 # unverified initial
"""
import numpy as np
import polars as pl

WINS = (1, 3, 6, 12, 24, 42)
ZWIN = 180  # 이례성 기준 과거 봉 수(4H ≈ 30일)
RKWIN = (24, 120)
SHAPE = 12
PRICE_LIKE = ("px", "btc")
POSITIVE = ("vol", "oi", "dvol", "atrp", "bbw", "top_ls", "g_ls")
LEVEL = ("tbr", "fund", "rsi")


def _chg(e, src, w):
    if src in PRICE_LIKE:
        return (e.log() - e.log().shift(w)) / pl.col("atrp").clip(1e-6)  # ATR% 단위 수익
    if src in POSITIVE:
        return e.clip(1e-12).log() - e.clip(1e-12).log().shift(w)
    return e - e.shift(w)


def add_dynamics(df):
    """df: 한 종목, 시간순. 원천 열(px, vol, tbr, oi, fund, top_ls, g_ls, dvol, atrp, bbw, rsi, btc)이 있어야 함."""
    srcs = [s for s in PRICE_LIKE + POSITIVE + LEVEL if s in df.columns]
    ex = []
    for s in srcs:
        e = pl.col(s).cast(pl.Float64)
        for w in WINS:
            c = _chg(e, s, w)
            ex.append(c.alias(f"dy_chg_{s}_{w}"))
    df = df.with_columns(ex)
    ex = []
    for s in srcs:
        for w in WINS:
            c = pl.col(f"dy_chg_{s}_{w}")
            ex.append((c - c.shift(w)).alias(f"dy_acc_{s}_{w}"))
            ex.append(((c - c.rolling_mean(ZWIN, min_samples=60)) / c.rolling_std(ZWIN, min_samples=60).clip(1e-9)).alias(f"dy_z_{s}_{w}"))
        e = pl.col(s).cast(pl.Float64)
        for w in RKWIN:
            ex.append((e.rolling_rank(w, min_samples=w // 2) / w).alias(f"dy_rk_{s}_{w}"))
        for w in (6, 24):  # 기울기: 공분산(x, 시간)/분산(시간), 원천 표준편차 단위
            n = w; tt = pl.int_range(pl.len()).cast(pl.Float64)
            cov = (e * tt).rolling_mean(n) - e.rolling_mean(n) * tt.rolling_mean(n)
            var_t = (n * n - 1) / 12
            ex.append((cov / var_t / e.rolling_std(ZWIN, min_samples=60).clip(1e-12)).alias(f"dy_slope_{s}_{w}"))
    df = df.with_columns(ex)
    # 연속: 같은 부호 1봉 변화가 이어진 수
    st = {}
    for s in srcs:
        x = df[f"dy_chg_{s}_1"].to_numpy(); out = np.zeros(len(x))
        for i in range(1, len(x)):
            sg = np.sign(x[i]) if np.isfinite(x[i]) else 0
            out[i] = (out[i - 1] + sg if np.sign(out[i - 1]) == sg and sg != 0 else sg)
        st[f"dy_streak_{s}"] = out
    df = df.with_columns(**{k: pl.Series(v) for k, v in st.items()})
    # 관계: 가격 변화 대 다른 원천 변화(같은 창)
    rel = []
    for other in ("oi", "vol", "tbr", "fund", "top_ls", "g_ls", "dvol", "btc"):
        if other not in srcs:
            continue
        for w in (3, 12, 42):
            a, b = pl.col(f"dy_chg_px_{w}"), pl.col(f"dy_chg_{other}_{w}")
            rel.append((a.sign() * b.sign()).alias(f"dy_rel_px_{other}_{w}"))
            rel.append((a * b).alias(f"dy_relx_px_{other}_{w}"))
    df = df.with_columns(rel)
    # 모양: 최근 SHAPE 봉 하나하나
    one = pl.col("dy_chg_px_1"); vz = pl.col("dy_z_vol_1")
    df = df.with_columns([one.shift(k).alias(f"dy_sh_ret_{k}") for k in range(SHAPE)]
                         + [vz.shift(k).alias(f"dy_sh_vol_{k}") for k in range(SHAPE)]
                         + [(pl.col("tbr") - 0.5).shift(k).alias(f"dy_sh_tbr_{k}") for k in range(SHAPE)])
    return df
