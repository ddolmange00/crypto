"""TERDIEN V2 사양 비교 (2026-10-25 2차) — 같은 사양을 개발 창(분기 워크포워드 표본 밖)과 최근 창(개발 창 전체로 학습한
모델 1개 적용)에서 함께 잰다. 최근 창은 이전에도 여러 번 쓴 창이라 판정이 아니라 일관성 확인용이다. 최종 판정은 앞으로의 섀도우.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_eval.py <feats: all|compact|nopat> <rank top 예 0.3> [trend_rule 1|0]
"""
import json
import os
import sys

import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingClassifier

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import terdien_v2 as V
import terdien_v2_panel as P

PAT = ("div_", "tl_", "struct", "bos", "choch", "dbl", "tri", "flag", "sqz", "macd", "stoch", "obv", "vdry", "d_sw")
EXIT = dict(V.FINAL["exit"], struct=os.environ.get("TV2_STRUCT") == "1")
if os.environ.get("TV2_TRAIL"):  # 추적 폭(4H ATR 배수) 비교용
    EXIT["trail_m"] = float(os.environ["TV2_TRAIL"])
if os.environ.get("TV2_TRAIL_LONG"):  # 롱만 넓은 추적(큰 상승 추세를 초입에서 털리지 않게) — 사전 등록 1회 시도
    EXIT["trail_long"] = float(os.environ["TV2_TRAIL_LONG"])
EXH = 3.5  # 과열 끝: 돌파 쪽 직전 3봉 등락 > 3.5 ATR(개발 창 돌파 사건 상위 약 10 %) # unverified initial
CTX = ("d1_e50", "brk_dist", "btc_d1_e50", "w1_e20", "h4_r3")


def pick(feats, mode):
    if mode == "compact":
        return V.compact(feats)
    if mode == "hyp":
        return V.hyp(feats)
    if mode in ("dyn", "dyn+compact"):
        return V.dynamic(feats, with_compact=mode == "dyn+compact")
    if mode == "nopat":
        return [f for f in feats if not any(p in f for p in PAT)]
    return feats


def recent_oos(mode):
    every = P.CORE + P.ALTS if os.environ.get("TV2_TRAIN") == "all" else None
    dev = V.aligned(V.load("dev", every).filter(pl.col("brk48") != 0)); rc = V.aligned(V.load("recent").filter(pl.col("brk48") != 0))
    feats = [f for f in pick(V.features(dev), mode) if f in rc.columns]
    y = V.brk_label(dev); ok = np.isfinite(y)
    X = dev.select(feats).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan
    m = HistGradientBoostingClassifier(**dict(V.HGB_BRK, monotonic_cst=[V.MONO.get(f, 0) for f in feats])).fit(X[ok], y[ok])
    Xr = rc.select(feats).to_numpy().astype(np.float32); Xr[~np.isfinite(Xr)] = np.nan
    return rc.select("sym", "t", "c", "atr", "entry", "brk48", *CTX, *[c for c in rc.columns if c.startswith(("yl_", "ys_"))]).with_columns(
        p=pl.Series(m.predict_proba(Xr)[:, 1]), onset=pl.lit(True))


def trend_rule(o, rule="1"):
    """1 = 롱은 일봉 EMA50 위에서만 · 2 = 1 + 숏은 일봉 EMA50 아래에서만 · 3 = 1 + 숏은 BTC 일봉 EMA50 아래에서만(시장 국면)."""
    o = o.filter(~((pl.col("brk48") > 0) & (pl.col("d1_e50") <= 0)))
    if rule == "2":
        o = o.filter(~((pl.col("brk48") < 0) & (pl.col("d1_e50") >= 0)))
    side = pl.col("brk48").sign()
    if "w" in rule:  # 주봉 EMA20 쪽으로의 돌파만(박스권·역추세 가짜 돌파 거르기)
        o = o.filter(pl.col("w1_e20") * side > 0)
    if "x" in rule:  # 과열 끝 돌파 보류
        o = o.filter(pl.col("h4_r3") * side <= EXH)
    if rule == "3":
        o = o.filter(~((pl.col("brk48") < 0) & (pl.col("btc_d1_e50") >= 0)))
    return o


def main():
    mode, top = sys.argv[1], float(sys.argv[2]); rule = sys.argv[3] if len(sys.argv) > 3 else "1"
    src = {"compact": "oos_brk_compact.parquet", "nopat": "oos_brk_nopat1.parquet", "all": "oos_brk_nopat0.parquet",
           "dyn": "oos_brk_dyn.parquet", "dyn+compact": "oos_brk_dyncompact.parquet", "hyp": "oos_brk_hyp.parquet"}[mode]
    train_all = os.environ.get("TV2_TRAIN") == "all"  # 학습은 40종목 전체, 매매·판정은 메이저만
    if os.environ.get("TV2_UNIV", "major") == "major" and not train_all:  # 개발 창 표본 밖 예측도 같은 종목군으로 만든 파일
        src = src.replace(".parquet", "_major.parquet")
    dev = pl.read_parquet(os.path.join(P.OUT, src))
    if train_all:
        dev = dev.filter(pl.col("sym").is_in(P.MAJOR))
    if any(c not in dev.columns for c in CTX):
        dev = dev.drop(*CTX, strict=False)
        pan = pl.concat([pl.read_parquet(os.path.join(P.OUT, f)).select("sym", "t", *CTX) for f in os.listdir(P.OUT) if f.startswith("panel_240_dev_")])
        dev = dev.join(pan, on=["sym", "t"], how="left")
    rec = recent_oos(mode)
    res = {}
    for seg, o in (("dev", dev), ("recent", rec)):
        o = trend_rule(o, rule) if rule != "0" else o
        fn = f"oos_eval_{seg}.parquet"; o.write_parquet(os.path.join(P.OUT, fn))
        tr, _ = V.run_trades(p_file=os.path.join(P.OUT, fn), conf=-top, exit_cfg=EXIT, seg=seg, out_name=f"trades_eval_{seg}.parquet")
        res[seg] = V.summarize(tr, f"[{seg}] {mode} 상위 {top*100:.0f}% 추세규칙 {rule}")
        for L in (False, True):
            g = tr.filter(pl.col("long") == L)
            if g.height:
                print(f"     {'롱' if L else '숏'} n={g.height} 평균 {g['net'].mean():+.3f}R")
    V.record_trial("eval", dict(univ="major", train=os.environ.get("TV2_TRAIN", "major"), feats=mode, rank_top=top, trend_rule=rule, exit=EXIT, exh=EXH), res)


if __name__ == "__main__":
    main()
