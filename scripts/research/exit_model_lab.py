"""거래별 익절 폭 예측 실험 (2026-10-22, 정민님 "그 진입의 정확한 익절만큼 다 먹고 나오는 지표").

기준 행 = exit_overlap_lab 최종 후보 (TIDE DVOL 수정 + 점시간 겹침 α=1, 48h·1.5 %).
각 거래의 1분봉 경로(진입 ~ 보유 한도)를 R 단위로 본다. 손절은 원래 손절폭 그대로이고, 같은 1분봉에서 손절·익절이 둘 다 닿으면 손절이 먼저라고 본다.
  천장(ORACLE)  손절 전 최대 유리 이동(MFE)에서 정확히 청산 = '완벽한 익절 지표'의 상한. 미래를 아는 값이라 비교용일 뿐이다.
  고정 익절 b   b ∈ BUCKETS R 에서 익절, 손절, 또는 보유 한도 종가.
  예측 익절     진입 시점 피처로 버킷별 결과 R 을 예측하고 최댓값 버킷 선택. 분기마다 확장 창으로 재학습(점시간),
                학습 거래 < MIN_TRAIN 이면 원래 청산을 쓴다. 2026 창은 OOS 전체로 학습한 모델 1개.
비용 = 왕복 2·COST (펀딩 제외 — 원래 행 net 은 펀딩 포함이라 '원래 청산'은 원래 net 을 쓴다).

Usage: py -3.12 scripts/research/exit_model_lab.py
"""
import os
import sys

import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingRegressor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import exit_overlap_lab as L
import minimax_tide as MT
import portfolio_eval as PE
from trend_scan2 import COST

H = 3600 * 10**6
DAY = 24 * H
BUCKETS = (0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0, 12.0)
HOLD = {"H1SIG": 3 * DAY}  # 보유 한도: 원래 청산과 이 값 중 긴 쪽 (기본 7일)
HOLD_DEFAULT = 7 * DAY
MIN_TRAIN = 300
SYMS = ("BTC", "ETH", "SOL", "XRP")
SLEEVES = ("A_TP3", "ASIG", "H1SIG", "SHU")


def paths(rows, B):
    """거래별: 버킷 결과 R, 버킷 청산 시각, 천장 R·시각."""
    out = []
    for r in rows:
        if r["sl"] not in PE.RISK_BASE:
            out.append(None); continue
        a = B[r["sym"]]; n = len(a["t"])
        i0 = min(int(np.searchsorted(a["t"], r["t"])), n - 1)
        t_end = max(r["t_exit"], r["t"] + HOLD.get(r["sl"], HOLD_DEFAULT))
        i1 = max(i0 + 1, min(int(np.searchsorted(a["t"], t_end)), n))
        px = float(a["o"][i0]); sp = r["stop_pct"]; L_ = bool(r.get("long", True))
        hi, lo = a["h"][i0:i1], a["l"][i0:i1]
        fav = ((hi / px - 1) if L_ else (1 - lo / px)) / sp
        adv = ((1 - lo / px) if L_ else (hi / px - 1)) / sp
        s_hit = np.nonzero(adv >= 1.0)[0]
        s_idx = int(s_hit[0]) if len(s_hit) else len(fav)
        cost = 2 * COST / sp
        cl = float(a["c"][i1 - 1]); end_r = ((cl / px - 1) if L_ else (1 - cl / px)) / sp
        fb = fav[:s_idx]  # 손절 전(손절 봉 제외 — 같은 봉은 손절 먼저)
        res = {}
        for b in BUCKETS:
            hit = np.nonzero(fb >= b)[0]
            if len(hit):
                res[b] = (b - cost, int(a["t"][i0 + hit[0]]) + 60 * 10**6)
            elif s_idx < len(fav):
                res[b] = (-1.0 - cost, int(a["t"][i0 + s_idx]) + 60 * 10**6)
            else:
                res[b] = (end_r - cost, int(a["t"][i1 - 1]) + 60 * 10**6)
        if len(fb):
            k = int(fb.argmax()); orc = (max(float(fb[k]), 0.0) - cost, int(a["t"][i0 + k]) + 60 * 10**6)
        else:
            orc = (-1.0 - cost, int(a["t"][i0]) + 60 * 10**6)
        out.append(dict(res=res, oracle=orc))
    return out


def feats(r, base_r):
    f = [float(r.get(k, 0.0)) for k in MT.TERM_KEYS] + [float(r.get("tide", 0.0)), float(r.get("tide_s", 0.0)),
         float(r["z"]), float(np.log(r["stop_pct"])), 1.0 if r.get("long", True) else 0.0,
         float(r.get("wmul", 1.0)) / max(float(base_r.get("wmul", 1.0)), 1e-12),
         float((r["t"] // H) % 24)]
    f += [1.0 if r["sl"] == s else 0.0 for s in SLEEVES] + [1.0 if r["sym"] == s else 0.0 for s in SYMS]
    return f


def with_exit(rows, P, choice):
    """choice[i] = 버킷 / 'oracle' / None(원래 청산)."""
    out = []
    for i, r in enumerate(rows):
        c = choice[i] if i < len(choice) else None
        if P[i] is None or c is None:
            out.append(r); continue
        net, te = P[i]["oracle"] if c == "oracle" else P[i]["res"][c]
        out.append(dict(r, net=net, t_exit=max(te, r["t"] + 1)))
    return out


def fit(X, Y):
    return [HistGradientBoostingRegressor(max_iter=200, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=40,
                                          l2_regularization=1.0, random_state=0).fit(X, Y[:, j]) for j in range(Y.shape[1])]


def predict_choice(models, X):
    pr = np.column_stack([m.predict(X) for m in models])
    return [BUCKETS[j] for j in pr.argmax(1)], pr


def main():
    rows, rows26 = PE.base_rows()
    q0, q26 = L.panels("_dvfix"); t1, t2 = L.tide_rows(rows, rows26, q0, q26)
    B, B26 = L.load_bars("oos"), L.load_bars("2026")
    c1 = L.apply_overlap(t1, L.clusters(t1, B, 48, 0.015), 1.0)
    c2 = L.apply_overlap(t2, L.clusters(t2, B26, 48, 0.015), 1.0)
    P1, P2 = paths(c1, B), paths(c2, B26)
    idx1 = [i for i, p in enumerate(P1) if p is not None]; idx2 = [i for i, p in enumerate(P2) if p is not None]
    print(f"거래 OOS {len(idx1)} / 2026 {len(idx2)}")

    # 거래 평균 R (1R 동일 가중) — 원래 / 천장 / 고정 버킷
    def avg(P, idx, rows_, key):
        if key == "orig":
            return np.mean([rows_[i]["net"] for i in idx])
        return np.mean([(P[i]["oracle"] if key == "oracle" else P[i]["res"][key])[0] for i in idx])
    print("거래당 평균 R:", {k: (round(avg(P1, idx1, c1, k), 3), round(avg(P2, idx2, c2, k), 3)) for k in ("orig", "oracle") + BUCKETS})

    res = []
    res += L.show("원래 청산", c1, c2, caps=(0.5, 0.6))
    res += L.show("천장: 손절 전 최고점 정확 청산(미래값)", with_exit(c1, P1, ["oracle"] * len(c1)), with_exit(c2, P2, ["oracle"] * len(c2)), caps=(0.5,))
    for b in (2.0, 3.0, 4.0, 6.0):
        res += L.show(f"고정 익절 {b}R", with_exit(c1, P1, [b] * len(c1)), with_exit(c2, P2, [b] * len(c2)), caps=(0.5, 0.6))

    # 예측 익절 — 분기 확장 창 재학습 (점시간: 학습은 '이미 청산이 끝난' 거래만)
    X1 = {i: feats(c1[i], t1[i]) for i in idx1}
    Y1 = {i: [P1[i]["res"][b][0] for b in BUCKETS] for i in idx1}
    T_end = {i: max(P1[i]["res"][b][1] for b in BUCKETS) for i in idx1}  # 모든 버킷 결과가 확정되는 시각
    choice = [None] * len(c1); q0t = PE.US("2023-02-01")
    pred_gain = []
    for qn in range(9):
        a, b_ = q0t + qn * 91 * DAY, q0t + (qn + 1) * 91 * DAY
        tr = [i for i in idx1 if T_end[i] <= a]
        te = [i for i in idx1 if a <= c1[i]["t"] < b_]
        if len(tr) < MIN_TRAIN or not te:
            continue
        ms = fit(np.array([X1[i] for i in tr]), np.array([Y1[i] for i in tr]))
        ch, pr = predict_choice(ms, np.array([X1[i] for i in te]))
        for i, c in zip(te, ch):
            choice[i] = c
        real = np.array([Y1[i] for i in te])
        pred_gain.append((qn, len(tr), len(te), float(np.mean([real[k, BUCKETS.index(c)] for k, c in enumerate(ch)])),
                          float(np.mean([c1[i]["net"] for i in te])), float(np.corrcoef(pr.ravel(), real.ravel())[0, 1])))
    print("분기(번호, 학습, 시험, 예측익절 평균R, 원래 평균R, 예측-실현 상관):")
    for g in pred_gain:
        print("  ", tuple(round(x, 3) if isinstance(x, float) else x for x in g))
    ms_all = fit(np.array([X1[i] for i in idx1]), np.array([Y1[i] for i in idx1]))
    ch2, _ = predict_choice(ms_all, np.array([feats(c2[i], t2[i]) for i in idx2]))
    choice2 = [None] * len(c2)
    for i, c in zip(idx2, ch2):
        choice2[i] = c
    used = [c for c in choice if c is not None]
    print("선택 버킷 분포(OOS):", {b: used.count(b) for b in BUCKETS}, "| 원래 청산 유지:", sum(1 for i in idx1 if choice[i] is None))
    res += L.show("예측 익절(분기 재학습, 초기 구간 원래 청산)", with_exit(c1, P1, choice), with_exit(c2, P2, choice2), caps=(0.5, 0.6))
    pl.DataFrame(res).write_csv(os.path.join(L.OUT, "exit_model_lab.csv"))


if __name__ == "__main__":
    main()
