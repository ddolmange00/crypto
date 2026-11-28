"""TERDIEN V2 패널 (2026-10-25, 정민님 "terdienV2 엔진 만들어서 차트 위에 표시 … 모든 변동성 시작지점에서 정확하게
롱/숏 맞추는지"). 종목마다 1시간 봉 한 행 = 그 봉 마감 시각에 알 수 있는 특성 + 그 뒤 실제 경로(라벨).

시각 규약(선행 금지):
  · 봉 특성은 봉 마감 시각 t_close 까지의 1분봉만 쓴다. 4H·1D 특성은 t_close 이전에 마감된 상위 봉만(as-of).
  · 맥락 원천은 available_at(알려진 시각) 기준 as-of: 펀딩(정산 시각), OI·롱숏(5분, available_at), DVOL(봉 시작 + 1h,
    feature_scan.dvol_series), 공포탐욕·스테이블코인(available_at_us). BTC 특성은 BTC 패널의 같은 t_close 행.
  · 라벨은 t_close 다음 1분부터의 1분봉 경로: 진입가 = 다음 1분 시가. 롱/숏 각각 손절(진입 ∓ m·ATR)과 목표(± m·ATR)
    중 먼저 닿은 쪽(같은 1분에 둘 다 = 손절로 처리, 보수), 최대 H 시간. MFE·MAE(ATR 단위)도 함께.
저장: data/research_v3/terdien_v2/panel_<seg>_<SYM>.parquet (열 지향, 종목·구간마다 1파일, 다시 만들면 덮어씀).
창: 개발 DEV = RES-V3-02(2021-08-01~2025-09-11) · 최근 RECENT = 2026-05-15~ · 최종 시험 TEST = VAL-V3-01 은 1회만(--seg test).
사용: py -3.12 scripts/research/terdien_v2_panel.py dev BTC ETH ...   (기본 = 전체 종목)
"""
import os
import sys
import time

import numpy as np
import polars as pl
from numba import njit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import feature_scan as F
import terdien_v2_patterns as PT
import terdien_v2_dynamics as DY

OUT = os.path.join(E.ROOT, "data", "research_v3", "terdien_v2")
LAKE = os.path.join(E.ROOT, "data", "lake")
SEGS = {"dev": ("2021-08-01", "2025-09-11"), "recent": ("2026-05-15", "2026-10-20"), "test": ("2025-10-01", "2026-05-14"),
        "live": ("2026-06-01", "2026-10-24")}  # live = 현황판(terdien_v2_board) — 판정·학습에 쓰지 않음
CORE = ["BTC", "ETH", "SOL", "XRP"]
# 판단·매매 대상(정민님 2026-10-25 "잡알트는 안 한다, 비트코인이랑 메이저 알트로"): 시총 상위 메이저만. BNB 는 FINAL_LOCK(~2026-03)이라
# 개발 창에서 빠진다. ALTS 패널은 연구 비교용으로 남지만 학습·평가 기본값은 MAJOR 다.
MAJOR = CORE + ["DOGE", "ADA", "TRX", "LINK", "AVAX", "LTC", "BCH", "DOT"]
ALTS = ["ADA", "AVAX", "DOGE", "LINK", "LTC", "DOT", "TRX", "BCH", "ETC", "ATOM", "NEAR", "FIL", "UNI", "AAVE", "XLM", "ALGO",
        "EOS", "DASH", "ZEC", "XTZ", "THETA", "VET", "SAND", "MANA", "AXS", "CHZ", "CRV", "COMP", "SNX", "GRT", "EGLD", "KSM", "RUNE", "HBAR",
        "ZIL", "ENJ"]
H = 3600 * 10**6
MIN = 60 * 10**6
BAR = int(os.environ.get("TV2_TF", "60"))  # 기준 봉(분): 60 = 1시간 · 240 = 4시간
FWD = (6, 12)  # 큰 움직임 라벨 창(기준 봉 수) # unverified initial
HORIZON_BARS = 48  # 라벨 최대 보유 = 기준 봉 48개(1H 2일 · 4H 8일) # unverified initial
# 시간봉 블록: (접두어, 분) — 첫 줄이 기준 봉, 나머지는 as-of(그 시각까지 마감된 봉)
BLOCKS = {60: (("h1", 60), ("h4", 240), ("d1", 1440)), 240: (("h4", 240), ("h1", 60), ("d1", 1440), ("w1", 10080))}[BAR]
BP = BLOCKS[0][0]  # 기준 봉 접두어
TAG = "" if BAR == 60 else f"{BAR}_"  # 파일 이름: panel_<TAG><seg>_<SYM>
PAIRS = ((1.0, 1.0), (1.5, 1.5), (2.0, 2.0), (3.0, 3.0), (1.0, 2.0), (1.5, 3.0), (1.0, 3.0), (2.0, 4.0))  # (손절, 목표) ATR 배수 # unverified initial


# ------------------------------------------------------------------ 지표
def rsi(c, n=14):
    d = np.diff(c, prepend=c[0]); up = np.where(d > 0, d, 0.0); dn = np.where(d < 0, -d, 0.0)
    au, ad = np.empty_like(c), np.empty_like(c); au[0], ad[0] = up[0], dn[0]; a = 1 / n
    for i in range(1, len(c)):
        au[i] = au[i - 1] + a * (up[i] - au[i - 1]); ad[i] = ad[i - 1] + a * (dn[i] - ad[i - 1])
    return 100 - 100 / (1 + au / np.maximum(ad, 1e-12))


def adx(h, l, c, n=14):
    up = np.diff(h, prepend=h[0]); dn = -np.diff(l, prepend=l[0])
    pdm = np.where((up > dn) & (up > 0), up, 0.0); ndm = np.where((dn > up) & (dn > 0), dn, 0.0)
    pc = np.concatenate([[c[0]], c[:-1]]); tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
    a = 1 / n; atr = np.empty_like(c); p = np.empty_like(c); m = np.empty_like(c); atr[0], p[0], m[0] = tr[0], pdm[0], ndm[0]
    for i in range(1, len(c)):
        atr[i] = atr[i - 1] + a * (tr[i] - atr[i - 1]); p[i] = p[i - 1] + a * (pdm[i] - p[i - 1]); m[i] = m[i - 1] + a * (ndm[i] - m[i - 1])
    pdi = 100 * p / np.maximum(atr, 1e-12); ndi = 100 * m / np.maximum(atr, 1e-12)
    dx = 100 * abs(pdi - ndi) / np.maximum(pdi + ndi, 1e-12)
    return E.ema(dx, n), pdi - ndi


def roll(x, n, fn):
    return getattr(pl.Series(x), f"rolling_{fn}")(n).to_numpy()


def tf_block(b, pre):
    """한 시간봉 프레임(b: t, o, h, l, c, v, tb, close_t)의 특성 — 각 행 = 그 봉 마감 시점."""
    o, h, l, c, v = (b[x].to_numpy().astype(float) for x in ("o", "h", "l", "c", "v"))
    atr = E.wilder_atr(b, 14); atrl = E.wilder_atr(b, 100)
    e20, e50, e200 = E.ema(c, 20), E.ema(c, 50), E.ema(c, 200)
    ax, di = adx(h, l, c)
    hi20, lo20 = roll(h, 20, "max"), roll(l, 20, "min"); hi55, lo55 = roll(h, 55, "max"), roll(l, 55, "min")
    bbw = 4 * roll(c, 20, "std") / np.maximum(roll(c, 20, "mean"), 1e-12)
    bbp = pl.Series(bbw).rolling_rank(120).to_numpy() / 120
    lv = np.log(np.maximum(v, 1e-12)); vz = (lv - roll(lv, 120, "mean")) / np.maximum(roll(lv, 120, "std"), 1e-9)
    ret = lambda k: (c - np.concatenate([np.full(k, np.nan), c[:-k]])) / np.maximum(atr, 1e-12)
    out = {
        f"{pre}_r1": ret(1), f"{pre}_r3": ret(3), f"{pre}_r12": ret(12),
        f"{pre}_atrp": atr / c, f"{pre}_atr_ratio": atr / np.maximum(atrl, 1e-12),
        f"{pre}_body": (c - o) / np.maximum(atr, 1e-12), f"{pre}_range": (h - l) / np.maximum(atr, 1e-12),
        f"{pre}_clv": (c - l) / np.maximum(h - l, 1e-12) - 0.5,
        f"{pre}_e20": (c - e20) / np.maximum(atr, 1e-12), f"{pre}_e50": (c - e50) / np.maximum(atr, 1e-12),
        f"{pre}_e200": (c - e200) / np.maximum(atr, 1e-12), f"{pre}_e20s": (e20 - np.roll(e20, 5)) / np.maximum(atr, 1e-12),
        f"{pre}_rsi": rsi(c), f"{pre}_adx": ax, f"{pre}_di": di,
        f"{pre}_dc20": (c - lo20) / np.maximum(hi20 - lo20, 1e-12) - 0.5, f"{pre}_dc55": (c - lo55) / np.maximum(hi55 - lo55, 1e-12) - 0.5,
        f"{pre}_bbp": bbp, f"{pre}_vz": vz, f"{pre}_bbw": bbw,
    }
    out[f"{pre}_e20s"][:5] = np.nan
    out.update(PT.pattern_block(o, h, l, c, v, b["tb"].to_numpy().astype(float), atr, out[f"{pre}_rsi"], pre))
    return pl.DataFrame({"close_t": b["close_t"].to_numpy(), **out}), atr


def resample(m1, minutes):
    """edge_scan.resample + 그 봉 테이커 매수량 합(tb)."""
    step = minutes * MIN
    return (m1.with_columns((pl.col("t") // step * step).alias("bt")).group_by("bt", maintain_order=True)
            .agg(pl.col("o").first(), pl.col("h").max(), pl.col("l").min(), pl.col("c").last(), pl.col("v").sum(), pl.col("tb").sum())
            .rename({"bt": "t"}).with_columns((pl.col("t") + step).alias("close_t")))


def asof_join(base_t, df, cols):
    """base_t 시각에 알려진 df 행(close_t ≤ base_t)의 cols."""
    idx = np.searchsorted(df["close_t"].to_numpy(), base_t, side="right") - 1
    ok = idx >= 0
    return {c: np.where(ok, df[c].to_numpy()[np.clip(idx, 0, None)], np.nan) for c in cols}


# ------------------------------------------------------------------ 라벨 (1분 경로)
@njit(cache=True)
def first_touch(mt, mo, mh, ml, t_close, atr, sl_m, tp_m, horizon_min):
    """각 기준 봉: 진입 = t_close 의 1분 시가. 롱·숏 × 배수: +1 목표 먼저, −1 손절 먼저, 0 시간 만료. MFE/MAE(ATR, 롱 기준)."""
    n = len(t_close); k = len(sl_m)
    lab_l = np.zeros((n, k), np.int8); lab_s = np.zeros((n, k), np.int8)
    t_l = np.zeros((n, k), np.int32); t_s = np.zeros((n, k), np.int32)
    mfe = np.full(n, np.nan); mae = np.full(n, np.nan); entry = np.full(n, np.nan); ok = np.zeros(n, np.bool_)
    j0 = 0
    for i in range(n):
        while j0 < len(mt) and mt[j0] < t_close[i]:
            j0 += 1
        if j0 >= len(mt) or mt[j0] != t_close[i] or not (atr[i] > 0):
            continue
        end = j0 + horizon_min
        if end > len(mt):
            continue
        if mt[end - 1] - mt[j0] > (horizon_min + 120) * 60_000_000:  # 결측 구간이 크면 라벨 없음
            continue
        px = mo[j0]; entry[i] = px; ok[i] = True
        a = atr[i]; hi = -1e18; lo = 1e18
        done_l = np.zeros(k, np.bool_); done_s = np.zeros(k, np.bool_)
        for j in range(j0, end):
            if mh[j] > hi:
                hi = mh[j]
            if ml[j] < lo:
                lo = ml[j]
            for q in range(k):
                ds = sl_m[q] * a; dt = tp_m[q] * a
                if not done_l[q]:
                    if ml[j] <= px - ds:
                        lab_l[i, q] = -1; done_l[q] = True; t_l[i, q] = j - j0 + 1
                    elif mh[j] >= px + dt:
                        lab_l[i, q] = 1; done_l[q] = True; t_l[i, q] = j - j0 + 1
                if not done_s[q]:
                    if mh[j] >= px + ds:
                        lab_s[i, q] = -1; done_s[q] = True; t_s[i, q] = j - j0 + 1
                    elif ml[j] <= px - dt:
                        lab_s[i, q] = 1; done_s[q] = True; t_s[i, q] = j - j0 + 1
        mfe[i] = (hi - px) / a; mae[i] = (px - lo) / a
    return lab_l, lab_s, t_l, t_s, mfe, mae, entry, ok


# ------------------------------------------------------------------ 맥락
def context_series(sym):
    """(이름 → (알려진 시각 us, 값)) — 종목 맥락."""
    con = __import__("duckdb").connect(); root = E.lake(sym); out = {}
    q = lambda stream, tcol, expr: con.execute(f"""select epoch_us({tcol})::BIGINT a, {expr} v
        from read_parquet('{root}/{sym}/{stream}/year=202[1-6]/*/*.parquet')
        qualify row_number() over (partition by {'open_time' if stream != 'funding_1m' else 'funding_time'} order by revision desc) = 1
        order by 1""").fetchnumpy()
    for name, stream, tcol, expr in (("oi", "open_interest_hist_1m", "available_at", E.real_sql("sum_open_interest_e8")),
                                     ("top_ls", "positioning_1m", "available_at", "top_position_long_short_ratio_e8/1e8"),
                                     ("g_ls", "positioning_1m", "available_at", "global_long_short_ratio_e8/1e8")):
        try:
            r = q(stream, tcol, expr); out[name] = (r["a"].astype(np.int64), r["v"].astype(float))
        except Exception:  # noqa: BLE001 — 알트 원천 일부 없음
            out[name] = (np.array([], np.int64), np.array([]))
    try:
        r = q("funding_1m", "funding_time", "funding_rate_e8/1e8"); out["fund"] = (r["a"].astype(np.int64), r["v"].astype(float))
    except Exception:  # noqa: BLE001
        out["fund"] = (np.array([], np.int64), np.array([]))
    if CTX_TOPUP is not None:  # 섀도우 신호 엔진: 레이크 뒤의 최근 값을 공개 REST 캐시로 잇는다(알려진 시각 기준, 레이크 마지막 이후만)
        for name, (a, v) in CTX_TOPUP(sym).items():
            ta, tv = out.get(name, (np.array([], np.int64), np.array([])))
            keep = a > (ta[-1] if len(ta) else -1)
            out[name] = (np.concatenate([ta, a[keep]]).astype(np.int64), np.concatenate([tv, v[keep]]).astype(float))
    return out


CTX_TOPUP = None  # sym → {"oi"|"top_ls"|"g_ls"|"fund": (알려진 시각 us, 값)} — 연구 실행에선 None
DVOL_TOPUP = None  # () → (알려진 시각 us, 값) — 연구 실행에선 None


def market_series():
    dv = F.load_json_rows(os.path.join(LAKE, "options", "dvol_btc.v1.json"))
    dt, dvv = F.dvol_series(dv)
    if DVOL_TOPUP is not None:
        a, v = DVOL_TOPUP(); keep = a > (dt[-1] if len(dt) else -1)
        dt = np.concatenate([dt, a[keep]]).astype(np.int64); dvv = np.concatenate([dvv, v[keep] * 1e8])
    fg = F.load_json_rows(os.path.join(LAKE, "sentiment", "fear_greed.v1.json"))
    st = F.load_json_rows(os.path.join(LAKE, "liquidity", "stablecoin_supply.v1.json"))
    fgt, fgv = F.series(fg, "at_us", "value", avail="available_at_us")
    stt, stv = F.series(st, "at_us", "total_circulating_usd_e8", avail="available_at_us")
    return {"dvol": (dt, dvv / 1e8), "fg": (fgt, fgv), "stable": (stt, stv)}


def chg(t_ref, v_ref, t, lag):
    a = F.asof_v(t_ref, v_ref, t); b = F.asof_v(t_ref, v_ref, t - lag)
    with np.errstate(divide="ignore", invalid="ignore"):
        return a / b - 1


def zscore_hist(t_ref, v_ref, t, days=90):
    """as-of 값의 직전 days일 z(그 기간 원천 값들로)."""
    out = np.full(len(t), np.nan)
    if not len(t_ref):
        return out
    c1 = np.concatenate([[0.0], np.cumsum(v_ref)]); c2 = np.concatenate([[0.0], np.cumsum(v_ref ** 2)])
    hi = np.searchsorted(t_ref, t, side="right"); lo = np.searchsorted(t_ref, t - days * 24 * H, side="right")
    n = hi - lo; ok = n >= 10
    m = np.where(ok, (c1[hi] - c1[lo]) / np.maximum(n, 1), np.nan)
    s = np.sqrt(np.maximum(np.where(ok, (c2[hi] - c2[lo]) / np.maximum(n, 1), np.nan) - m ** 2, 1e-30))
    cur = F.asof_v(t_ref, v_ref, t)
    out[ok] = ((cur - m) / s)[ok]
    return out


# ------------------------------------------------------------------ 종목 패널
def build(sym, seg, mkt):
    E.START, E.END = SEGS[seg]
    # 준비 구간: 일봉 EMA200·주봉 지표가 안정되려면 1년 이상 필요. 개발 창은 레이크 시작(2021-08)이 곧 창 시작이라 늘릴 수 없고
    # (늘리면 FINAL_LOCK 읽기), 그 뒤 구간은 400일 앞부터 읽는다 — 읽기만, 평가 창은 SEGS 그대로
    E.WARMUP_DAYS = 60 if seg == "dev" else 400
    m1 = E.load_1m(sym)  # 홀드아웃 잠금 검사 포함
    if m1.height < 120 * 1440:  # 상장 폐지·이름 변경(EOS → A 등)으로 이 구간 자료가 120일 미만이면 패널 없음
        stale = os.path.join(OUT, f"panel_{TAG}{seg}_{sym}.parquet")
        if os.path.exists(stale):
            os.remove(stale)  # 이 스크립트가 만든 이전 산출물만
        return 0
    # 라벨 경로는 창 끝을 넘지 않는다(창 밖 미래를 보지 않음): END 이후 1분봉은 load_1m 이 이미 잘라냄
    mt = m1["t"].to_numpy(); mo, mh, ml = (m1[x].to_numpy() for x in ("o", "h", "l"))
    b1 = resample(m1, BAR)
    f1, atr1 = tf_block(b1, BP)
    t_close = b1["close_t"].to_numpy().astype(np.int64)
    df = f1
    for pre, mins in BLOCKS[1:]:
        f, _ = tf_block(resample(m1, mins), pre)
        df = df.with_columns(**{k: pl.Series(v) for k, v in asof_join(t_close, f, [c for c in f.columns if c != "close_t"]).items()})
    # 15분 미시 구조: 마지막 15분 봉의 몸통·거래량, 테이커 불균형 1h/4h/24h, CVD 기울기
    tb, v = m1["tb"].to_numpy(), m1["v"].to_numpy()
    cv = np.concatenate([[0.0], np.cumsum(v)]); ctb = np.concatenate([[0.0], np.cumsum(tb)])
    cpv = np.concatenate([[0.0], np.cumsum(v * m1["c"].to_numpy())])
    ix = np.searchsorted(mt, t_close, side="left")
    def win(k_min):
        j = np.searchsorted(mt, t_close - k_min * MIN, side="left")
        return j
    for name, km in (("tk1", 60), ("tk4", 240), ("tk24", 1440)):
        j = win(km); vol = cv[ix] - cv[j]
        df = df.with_columns(pl.Series(name, np.where(vol > 0, (ctb[ix] - ctb[j]) / np.maximum(vol, 1e-12) - 0.5, np.nan)))
    j24 = win(1440); vwap = (cpv[ix] - cpv[j24]) / np.maximum(cv[ix] - cv[j24], 1e-12)
    c1 = b1["c"].to_numpy(); h1v, l1v = b1["h"].to_numpy(), b1["l"].to_numpy()
    df = df.with_columns(pl.Series("vwap24", (c1 - vwap) / np.maximum(atr1, 1e-12)))
    # 구조 돌파: 직전 48봉(이번 봉 제외) 고가·저가를 종가로 넘었나. 돌파 폭·직전 48봉 폭(ATR)·직전 고저 위치
    hh = pl.Series(h1v).shift(1).rolling_max(48).to_numpy(); ll = pl.Series(l1v).shift(1).rolling_min(48).to_numpy()
    brk = np.where(c1 > hh, 1, np.where(c1 < ll, -1, 0)).astype(np.int8)
    df = df.with_columns(brk48=pl.Series(brk), brk_dist=pl.Series(np.where(brk > 0, c1 - hh, np.where(brk < 0, ll - c1, 0)) / np.maximum(atr1, 1e-12)),
                         box48=pl.Series((hh - ll) / np.maximum(atr1, 1e-12)),
                         brk_prev=pl.Series(pl.Series(brk).shift(1).rolling_sum(12).to_numpy()))
    j15 = win(15); c15o = mo[np.clip(j15, 0, len(mo) - 1)]
    df = df.with_columns(pl.Series("m15_r", (c1 - c15o) / np.maximum(atr1, 1e-12)))
    # 종목 맥락
    ctx = context_series(sym)
    ft, fv = ctx["fund"]
    df = df.with_columns(fund=F.asof_v(ft, fv, t_close), fund_z=zscore_hist(ft, fv, t_close),
                         oi_c1=chg(*ctx["oi"], t_close, H), oi_c4=chg(*ctx["oi"], t_close, 4 * H), oi_c24=chg(*ctx["oi"], t_close, 24 * H),
                         oi_z=zscore_hist(*ctx["oi"], t_close, 30),
                         top_ls=F.asof_v(*ctx["top_ls"], t_close), top_ls_c24=chg(*ctx["top_ls"], t_close, 24 * H),
                         g_ls_z=zscore_hist(*ctx["g_ls"], t_close, 90))
    # 변화 특성의 원천(raw — 학습에 직접 넣지 않음, terdien_v2_dynamics)
    bv, btb = b1["v"].to_numpy().astype(float), b1["tb"].to_numpy().astype(float)
    df = df.with_columns(raw_px=pl.Series(c1), raw_vol=pl.Series(bv), raw_tbr=pl.Series(np.where(bv > 0, btb / np.maximum(bv, 1e-12), np.nan)),
                         raw_oi=F.asof_v(*ctx["oi"], t_close), raw_fund=F.asof_v(ft, fv, t_close), raw_g_ls=F.asof_v(*ctx["g_ls"], t_close),
                         raw_dvol=F.asof_v(*mkt["dvol"], t_close))
    # 시장 맥락
    df = df.with_columns(dvol=F.asof_v(*mkt["dvol"], t_close), dvol_c24=chg(*mkt["dvol"], t_close, 24 * H),
                         fg=F.asof_v(*mkt["fg"], t_close), stable_c30=chg(*mkt["stable"], t_close, 30 * 24 * H),
                         hour=((t_close // H) % 24).astype(np.int8), dow=((t_close // (24 * H) + 3) % 7).astype(np.int8))
    # 라벨
    lab_l, lab_s, t_l, t_s, mfe, mae, entry, ok = first_touch(mt, mo, mh, ml, t_close, atr1, np.array([p[0] for p in PAIRS]),
                                                             np.array([p[1] for p in PAIRS]), HORIZON_BARS * BAR)
    lab = {}
    for q, (s_, t_) in enumerate(PAIRS):
        tag = str(s_).replace(".", "p") if s_ == t_ else f"{s_}_{t_}".replace(".", "p")
        lab[f"yl_{tag}"] = np.where(ok, lab_l[:, q], np.nan); lab[f"ys_{tag}"] = np.where(ok, lab_s[:, q], np.nan)
        lab[f"tl_{tag}"] = np.where(ok, t_l[:, q], np.nan); lab[f"ts_{tag}"] = np.where(ok, t_s[:, q], np.nan)
    # 큰 움직임 라벨(기준 봉): 다음 FWD 봉 종가 변화·최대 상승·최대 하락(ATR 단위) — 특성 아님(f_ 접두어)
    fw = {}
    for nfw in FWD:
        cf = np.concatenate([c1[nfw:], np.full(nfw, np.nan)])
        hmax = pl.Series(h1v[::-1]).rolling_max(nfw).to_numpy()[::-1]; lmin = pl.Series(l1v[::-1]).rolling_min(nfw).to_numpy()[::-1]
        hmax = np.concatenate([hmax[1:], [np.nan]]); lmin = np.concatenate([lmin[1:], [np.nan]])
        fw[f"f_ret{nfw}"] = (cf - c1) / np.maximum(atr1, 1e-12)
        fw[f"f_up{nfw}"] = (hmax - c1) / np.maximum(atr1, 1e-12); fw[f"f_dn{nfw}"] = (c1 - lmin) / np.maximum(atr1, 1e-12)
    df = df.with_columns(**{k: pl.Series(v) for k, v in fw.items()})
    df = df.with_columns(sym=pl.lit(sym), t=pl.Series(t_close), o=b1["o"], h=b1["h"], l=b1["l"], c=b1["c"], atr=pl.Series(atr1),
                         entry=pl.Series(entry), mfe=pl.Series(mfe), mae=pl.Series(mae), **{k: pl.Series(v) for k, v in lab.items()})
    lo = int(np.datetime64(SEGS[seg][0], "us").astype(np.int64))
    df = df.filter(pl.col("t") >= lo)  # 워밍업 구간 행 제외
    os.makedirs(OUT, exist_ok=True)
    df.write_parquet(os.path.join(OUT, f"panel_{TAG}{seg}_{sym}.parquet"))
    return df.height


def add_btc_relative(seg, syms):
    """BTC 특성(같은 t) + 종목 상대 강도를 각 패널에 붙인다(BTC 패널이 먼저 있어야 함)."""
    p = lambda s: os.path.join(OUT, f"panel_{TAG}{seg}_{s}.parquet")
    b = pl.read_parquet(p("BTC")).select("t", btc_px="raw_px", btc_r1=f"{BP}_r1", btc_r12=f"{BP}_r12", btc_h4_r3="h4_r3", btc_d1_r3="d1_r3",
                                          btc_h4_e50="h4_e50", btc_d1_e50="d1_e50", btc_atrp=f"{BP}_atrp")
    for s in syms:
        if not os.path.exists(p(s)):
            continue
        d = pl.read_parquet(p(s)).drop([c for c in b.columns if c != "t"], strict=False)
        d = d.join(b, on="t", how="left").with_columns(rs12=pl.col(f"{BP}_r12") * pl.col(f"{BP}_atrp") - pl.col("btc_r12") * pl.col("btc_atrp"))
        d = d.drop([c for c in d.columns if c.startswith("dy_")]).sort("t")
        src = d.select("t", px="raw_px", vol="raw_vol", tbr="raw_tbr", oi="raw_oi", fund="raw_fund", top_ls="top_ls", g_ls="raw_g_ls",
                       dvol="raw_dvol", atrp=f"{BP}_atrp", bbw=f"{BP}_bbw", rsi=f"{BP}_rsi", btc="btc_px")
        dyn = DY.add_dynamics(src).drop(["px", "vol", "tbr", "oi", "fund", "top_ls", "g_ls", "dvol", "atrp", "bbw", "rsi", "btc"])
        d = d.join(dyn, on="t", how="left")
        d.write_parquet(p(s))


if __name__ == "__main__":
    seg = sys.argv[1]
    syms = sys.argv[2:] or CORE + [a for a in ALTS if os.path.isdir(os.path.join(E.ALT_LAKE, a))]
    if "BTC" not in syms:
        syms = ["BTC"] + syms
    mkt = market_series()
    for s in syms:
        t0 = time.time()
        print(s, build(s, seg, mkt), f"{time.time() - t0:.0f}s", flush=True)
    add_btc_relative(seg, syms)
