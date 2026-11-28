"""TERDIEN V2 섀도우 사양 동결 (2026-10-25, 정민님 "메이저로 판단" · 순서 연구 → 엔진 → 매매).
개발 창 + 최근 창의 40종목 돌파 사건으로 모델 1개를 학습해 저장하고, 사양·특성 순서·해시·사전 등록 합격 기준을 함께 남긴다.
VAL-V3-01 은 소모된 창이지만 BURNED 행이 아직 없어 읽지 않는다. 엔진·봇은 건드리지 않는다(섀도우 연결은 엔진 작업에서).
사용: TV2_TF=240 py -3.12 scripts/research/terdien_v2_freeze.py
"""
import hashlib
import json
import os
import sys
import time

import joblib
import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingClassifier

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import terdien_v2 as V
import terdien_v2_panel as P

OUT = os.path.join(P.OUT, "shadow_spec")
SPEC = dict(
    name="TERDIEN-V2-BRK4H", version="2026-10-25a",
    universe_trade=P.MAJOR, universe_train=P.CORE + P.ALTS, bar_min=240, breakout_bars=48,
    label=dict(pair=V.FINAL["pair"]), features="COMPACT", rank=dict(top=0.15, win_days=60, min_n=30, pool="메이저 돌파 사건"),
    rules=["롱은 종목 일봉 EMA50 위에서만"], exit=V.FINAL["exit"], cost_round_trip=V.COST, one_position_per_symbol=True,
    risk_per_trade=0.01,
)
# 사전 등록 합격 기준 — 섀도우 결과를 보기 전에 고정. 메이저 거래 기준.
PASS = dict(min_trades=40, avg_r_gt=0.0, t_ge=2.0, mtm_dd_lt=0.30,
            note="섀도우 시작 뒤 메이저 거래 40건이 쌓이면 1회 판정. 미달이면 사양 수정 없이 기각(재시도는 새 버전·새 기간).")


def main():
    os.makedirs(OUT, exist_ok=True)
    every = P.CORE + P.ALTS
    d = pl.concat([V.load(s, every) for s in ("dev", "recent")], how="diagonal_relaxed")
    d = V.aligned(d.filter(pl.col("brk48") != 0))
    feats = V.compact(V.features(d))
    y = V.brk_label(d); ok = np.isfinite(y)
    X = d.select(feats).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan
    cfg = dict(V.HGB_BRK, monotonic_cst=[V.MONO.get(f, 0) for f in feats])
    m = HistGradientBoostingClassifier(**cfg).fit(X[ok], y[ok])
    mp = os.path.join(OUT, "model.joblib"); joblib.dump(m, mp)
    sha = hashlib.sha256(open(mp, "rb").read()).hexdigest()
    spec = dict(SPEC, features_order=feats, hgb=cfg, model_sha256=sha, trained_at=int(time.time()), train_events=int(ok.sum()),
                train_t_max=int(d["t"].max()), pass_rule=PASS,
                evidence=dict(dev_major=dict(n=328, avg_r=0.344, t=3.85), recent_major=dict(n=34, avg_r=1.373, t=2.50),
                              val_40=dict(n=167, avg_r=0.37, t=1.96, note="절대 기준 p≥0.5 사양, 불합격"), trials=sum(1 for _ in open(V.TRIALS, encoding="utf-8"))))
    json.dump(spec, open(os.path.join(OUT, "spec.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    print(f"동결: 특성 {len(feats)} · 학습 사건 {ok.sum():,} · 모델 sha {sha[:12]} → {OUT}")


if __name__ == "__main__":
    main()
