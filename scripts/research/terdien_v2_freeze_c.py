"""TERDIEN V2 사양 c 엔진 동결 (2026-10-25, 정민님 "이번 연구 바탕으로 섀도우에서 돌아갈 전략 코드 수립하고 시그널 엔진 만들어서 넣어놔").
사양 a(shadow_spec/spec.json · model.joblib)는 이미 동결. 여기서는 사양 c 의 나머지:
  ADD = 기대값 3분류 모델(롱·숏 각각, terdien_v2_ev 와 같은 특성·설정) — 개발 + 최근 40종목 전체로 1회 학습해 저장.
  TL  = 일봉 추세선 돌파(terdien_v2_levels 종류 5) 상수 고정.
  매매 규칙 전부(진입·청산·묶음 관계·위험 크기)를 engine_c.json 한 파일에 숫자로 고정 — 엔진(scripts/ops/crypto_terdien_v2.py)은 이 파일만 읽는다.
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_freeze_c.py
"""
import hashlib
import json
import os
import sys
import time

os.environ["TV2_TF"] = "240"; os.environ["TV2_UNIV"] = "all"

import joblib
import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingClassifier

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import terdien_v2 as V
import terdien_v2_ev as EVM
import terdien_v2_eval as EV
import terdien_v2_panel as P

OUT = os.path.join(P.OUT, "shadow_spec")


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def main():
    every = P.CORE + P.ALTS
    d = pl.concat([V.load(s, every) for s in ("dev", "recent")], how="diagonal_relaxed")
    rc = V.load("recent", every)
    fs = EVM.feats_raw([c for c in d.columns if c in rc.columns])
    X = d.select(fs).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan
    models = {}
    for side, lab in (("long", f"yl_{EVM.PAIR}"), ("short", f"ys_{EVM.PAIR}")):
        y = d[lab].to_numpy(); ok = np.isfinite(y); yc = np.where(y > 0, 2, np.where(y < 0, 0, 1))
        m = HistGradientBoostingClassifier(**dict(V.HGB, min_samples_leaf=300, class_weight=None)).fit(X[ok], yc[ok])
        fn = os.path.join(OUT, f"ev_{side}.joblib"); joblib.dump(m, fn); models[side] = dict(file=os.path.basename(fn), sha256=sha(fn), classes=[int(c) for c in m.classes_], rows=int(ok.sum()))
        print(f"ADD {side}: 학습 {ok.sum():,}봉 · sha {models[side]['sha256'][:12]}", flush=True)
    a = json.load(open(os.path.join(OUT, "spec.json"), encoding="utf-8"))
    import terdien_v2_levels as LV
    eng = dict(
        name="TERDIEN-V2-C", version="2026-10-25c", frozen_at=int(time.time()), spec_c="spec_c.json",
        universe_trade=P.MAJOR, universe_breadth=every, bar_min=240,
        BASE=dict(model=dict(file="model.joblib", sha256=a["model_sha256"]), features=a["features_order"], breakout_bars=48,
                  rank=dict(top=0.15, win_days=60, min_n=30, pool="메이저 돌파 사건(추세 규칙 1 적용 뒤)"), long_needs_d1_e50_gt=0.0,
                  exit=dict(EV.EXIT), entry="4H 마감 다음 1분 시가", one_per_symbol=True),
        ADD=dict(models=models, features=fs, pair=EVM.PAIR, sl_atr=EVM.SL, tp_atr=EVM.TP, top=EVM.TOP, win_days=EVM.WIN_D, min_hist=500,
                 cost_round_trip=V.COST, ev="P(목표)·TP/SL − P(손절) − 비용/R, 롱·숏 중 큰 쪽, > 0 이고 직전 60일 메이저 봉 기대값 상위 10 %",
                 gate="BASE 가 열려 있고 같은 방향 · BASE 진입 뒤 · BASE 청산 때 함께 청산 · 한 번에 1개 · 최대 48봉"),
        TL=dict(tf_min=1440, kind=5, pivot_k=LV.K, line_look=LV.LINE_LOOK, line_touch_atr=LV.LINE_TOUCH, line_min_touch=LV.LINE_MIN_TOUCH,
                break_atr=0.25, body_atr=0.5, sl="선 반대쪽 0.5 일봉 ATR(최소 SL_FLOOR ATR)", sl_floor_atr=LV.SL_FLOOR, target_r=2.0, hold_days=20,
                source="terdien_v2_levels.events(TV2_LV_TF=1440) 의 kind 5 · sd · td 그대로", one_per_symbol=True),
        risk=dict(BASE=0.02, ADD=0.01, TL=0.02, per_symbol_open_cap=0.05),
        cost_round_trip=V.COST,
        pass_rule=json.load(open(os.path.join(OUT, "spec_c.json"), encoding="utf-8"))["shadow_pass"],
        source_sha={f: sha(os.path.join(os.path.dirname(os.path.abspath(__file__)), f))[:12]
                    for f in ("terdien_v2.py", "terdien_v2_panel.py", "terdien_v2_ev.py", "terdien_v2_levels.py", "terdien_v2_patterns.py", "edge_scan.py", "feature_scan.py")},
    )
    json.dump(eng, open(os.path.join(OUT, "engine_c.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    print(f"동결 → {OUT}/engine_c.json")


if __name__ == "__main__":
    main()
