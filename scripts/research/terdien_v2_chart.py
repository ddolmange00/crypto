"""TERDIEN V2 차트 확인 (2026-10-25, 정민님 "차트 위에 표시해보면서 … 롱 신호 줄 때 실제로 수익 잘 먹는지, 손절라인 잘
계산되고 익절라인 정교하게 나오는지 눈으로 확인"). 워크포워드 표본 밖 예측(oos_dev_<M>.parquet 또는 매매 결과)을 1시간
캔들 위에 그린다: 신호 자리(롱 ▲ 빨강 · 숏 ▼ 파랑, 한국 관례), 진입가, 손절선·익절선(신호 봉부터 결과가 난 시각까지),
결과(맞음 ○ · 틀림 ×), 확신도 p. 아래 칸 = 모델 확률 선과 4H 추세 맥락(EMA50 위/아래 배경).
출력: pipeline/results/session_20261025_terdien_v2_assets/<이름>.png
사용: py -3.12 scripts/research/terdien_v2_chart.py <SYM> <시작 YYYY-MM-DD> <일수> [이름] [trades 파일]
"""
import os
import sys

import matplotlib
import numpy as np
import polars as pl

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E  # noqa: E402
import terdien_v2_panel as P  # noqa: E402

ASSETS = os.path.join(E.ROOT, "pipeline", "results", "session_20261025_terdien_v2_assets")
plt.rcParams["font.family"] = ["Malgun Gothic", "sans-serif"]
UP, DN, BG, PANEL, INK, INK2, GRID = "#ff5a6a", "#4d8fff", "#111111", "#161616", "#e0e0e0", "#8c8c8c", "#2a2a2a"
H = 3600 * 10**6
TRAIL = float(os.environ.get("TV2_CHART_TRAIL", 4.0))  # 그림용 추적 거리(ATR) — terdien_v2.FINAL["exit"]["trail_m"] 과 같게, 0 = 추적 경로 안 그림


def draw(sym, start, days, name, trades):
    """trades: sym, t(신호 봉 마감), long, entry, sl, tp, t_exit, exit_px, net(R), p — 매매 결과 열."""
    lo = int(np.datetime64(start, "us").astype(np.int64)); hi = lo + days * 24 * H
    seg = next(s for s, (a, b) in P.SEGS.items() if np.datetime64(a) <= np.datetime64(start) < np.datetime64(b))
    pan = pl.read_parquet(os.path.join(P.OUT, f"panel_{P.TAG}{seg}_{sym}.parquet")).filter((pl.col("t") > lo) & (pl.col("t") <= hi))
    tr = trades.filter((pl.col("sym") == sym) & (pl.col("t") > lo) & (pl.col("t") <= hi))
    bh = P.BAR / 60  # 봉 길이(시간)
    x = (pan["t"].to_numpy() - P.BAR * 60 * 10**6 - lo) / H  # 봉 시작 시각(시간 단위)
    o, h, l, c = (pan[k].to_numpy() for k in ("o", "h", "l", "c"))
    fig, (ax, ax2) = plt.subplots(2, 1, figsize=(22, 10), gridspec_kw=dict(height_ratios=[4, 1]), sharex=True, facecolor=BG)
    for a in (ax, ax2):
        a.set_facecolor(PANEL); a.tick_params(colors=INK2, labelsize=9); a.grid(color=GRID, lw=0.5)
        for s in a.spines.values():
            s.set_color(GRID)
    up = c >= o
    ax.vlines(x + bh / 2, l, h, color=np.where(up, UP, DN), lw=0.7)
    ax.bar(x + bh / 2, np.abs(c - o), bottom=np.minimum(o, c), width=0.7 * bh, color=np.where(up, UP, DN), lw=0)
    trend = pan["d1_e50" if P.BAR >= 240 else "h4_e50"].to_numpy()
    for i in range(len(x)):
        if np.isfinite(trend[i]):
            ax2.axvspan(x[i], x[i] + bh, color=UP if trend[i] > 0 else DN, alpha=0.08, lw=0)
    n_ok = n_bad = 0
    for r in tr.iter_rows(named=True):
        xs = (r["t"] - lo) / H; xe = (r["t_exit"] - lo) / H if r["t_exit"] else xs + 48
        col = UP if r["long"] else DN; win = r["net"] > 0
        n_ok += win; n_bad += not win
        # 손절선 경로(4H 봉 근사): +1R 뒤 최고 유리 가격에서 TRAIL·ATR 따라감 — 실제 체결은 1분 경로(terdien_v2.simulate)
        d_ = 1 if r["long"] else -1; a_ = abs(r["entry"] - r["sl"]) / 2.0; best = r["entry"]; sl = r["sl"]; px, py = [xs], [sl]
        seg_b = pan.filter((pl.col("t") > r["t"]) & (pl.col("t") <= (r["t_exit"] or r["t"])))
        for bt, bh_, bl_ in zip(seg_b["t"].to_list(), seg_b["h"].to_list(), seg_b["l"].to_list()):
            fav = bh_ if d_ > 0 else bl_
            if (fav - best) * d_ > 0:
                best = fav
            if (best - r["entry"]) * d_ >= 2.0 * a_ and TRAIL > 0:
                ns = best - d_ * TRAIL * a_
                if (ns - sl) * d_ > 0:
                    sl = ns
            px.append((bt - lo) / H); py.append(sl)
        px.append(xe); py.append(sl)
        ax.step(px, py, where="post", color="#c8a040", lw=1.2, ls="--")
        if abs(r["tp"] - r["entry"]) <= 8 * abs(r["entry"] - r["sl"]):  # 추적 손절 방식(익절 20 ATR)은 고정 익절선 없음
            ax.plot([xs, xe], [r["tp"], r["tp"]], color="#5fbf7f", lw=1.2, ls="--")
        ax.plot([xs, xe], [r["entry"], r["exit_px"]], color=col, lw=1.0, alpha=0.8)
        y0 = r["entry"]
        ax.scatter([xs], [y0], marker="^" if r["long"] else "v", s=120, color=col, zorder=5, edgecolors=INK, linewidths=0.6)
        ax.scatter([xe], [r["exit_px"]], marker="o" if win else "x", s=70, color="#5fbf7f" if win else "#c8a040", zorder=5)
        ax.annotate(f"{r['p']:.2f}\n{r['net']:+.1f}R", (xs, y0), textcoords="offset points", xytext=(4, 10 if r["long"] else -22),
                    color=INK, fontsize=7.5)
    if "p" in pan.columns:
        pass
    pp = tr.select("t", "p")
    ax2.plot((pp["t"].to_numpy() - lo) / H, pp["p"].to_numpy(), "o", color=INK2, ms=3)
    ax2.axhline(0.5, color=GRID); ax2.set_ylim(0, 1); ax2.set_ylabel("모델 확률", color=INK2)
    ticks = np.arange(0, days * 24 + 1, 24 * max(1, days // 20))
    ax2.set_xticks(ticks); ax2.set_xticklabels([str(np.datetime64(lo + int(k) * H, "us"))[5:10] for k in ticks])
    ax.set_title(f"TERDIEN V2 · {sym} {P.BAR // 60}H · {start} +{days}일 · 신호 {len(tr)} (이김 {n_ok} / 짐 {n_bad}) · 노랑 점선 = 손절선 경로(+1R 뒤 추적) · 초록 = 고정 익절 · ○ 이익 청산 × 손실 청산",
                 color=INK, fontsize=12, loc="left")
    os.makedirs(ASSETS, exist_ok=True)
    path = os.path.join(ASSETS, f"{name}.png")
    fig.tight_layout(); fig.savefig(path, dpi=80, facecolor=BG); plt.close(fig)
    return path


if __name__ == "__main__":
    sym, start, days = sys.argv[1], sys.argv[2], int(sys.argv[3])
    name = sys.argv[4] if len(sys.argv) > 4 else f"{sym}_{start}"
    tf = sys.argv[5] if len(sys.argv) > 5 else os.path.join(P.OUT, "trades_dev.parquet")
    print(draw(sym, start, days, name, pl.read_parquet(tf)))
