"""Contact sheets for visual comparison (2026-10-21, 정민님 "신호가 차트 어디에 어떻게 찍히고 지지·저항과 어떻게 다른지
눈으로 비교하면서 전략·시나리오·포지션관리 연구"). For one catalog signal, draws 12 winners and 12 losers (seeded sample,
research windows only): candles from 80 bars before to 40 bars after the signal bar, entry / stop / target lines, the support
and resistance visible AT the signal time (confirmed 4H swing pivots k=3 of the last 60 days, prior-week high/low), EMA20/50.
Output: pipeline/results/session_20261021_chart_study_assets/<signal>.png"""
import json, os, sys
import numpy as np, polars as pl
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E

OUT = os.path.join(E.ROOT, "pipeline", "results", "session_20261021_chart_study_assets")
plt.rcParams["font.family"] = ["Malgun Gothic", "sans-serif"]
UP, DN, BG, INK = "#ff5a6a", "#4d8fff", "#111111", "#a1a1a1"


def trades_for(sig):
    if sig["src"] == "pattern":
        P = pl.read_parquet(os.path.join(E.OUT, "pattern_lab.parquet"))
        d = P.filter((pl.col("pattern") == sig["pattern"]) & (pl.col("tf") == sig["tf"]) & (pl.col("dir") == sig["dir"]) & (pl.col("stop") == sig["stop"]) & (pl.col("exit") == sig["exit"]))
        return d.select(["sym", "t", "t_exit", "net", "stop_pct"]).with_columns(long=pl.lit(sig["dir"] == "롱"), exit=pl.lit(sig["exit"]))
    S = pl.read_parquet(os.path.join(E.OUT, "sleeves.parquet"))
    sl = {"PIS_LONG": ("PIS_LONG", True), "D1_LONG": ("D1_LONG", True)}.get(sig["id"])
    d = S.filter(pl.col("sl") == sl[0])
    return d.select(["sym", "t", "t_exit", "net", "stop_pct", "long"]).with_columns(exit=pl.lit("tp3"))


def levels_at(b4, k):
    """PIT S/R at 4H bar k: confirmed swing pivots (k=3) in the last 360 bars, prior-week high/low."""
    h, l = b4["h"].to_numpy(), b4["l"].to_numpy(); out = []
    for i in range(max(3, k - 360), k - 3):
        if h[i] == h[i - 3:i + 4].max(): out.append((h[i], "스윙 고점"))
        if l[i] == l[i - 3:i + 4].min(): out.append((l[i], "스윙 저점"))
    t = b4["t"].to_numpy(); wk = (t // (7 * 86400 * 10**6))
    cur = wk[k]; prev = (wk == cur - 1)
    if prev.any():
        out.append((h[prev].max(), "전주 고점")); out.append((l[prev].min(), "전주 저점"))
    return out


def draw(ax, b, k, tr, lv, tf_label):
    lo_i, hi_i = max(0, k - 80), min(len(b) - 1, k + 40)
    o, h, l, c = (b[x].to_numpy()[lo_i:hi_i + 1] for x in ("o", "h", "l", "c"))
    x = np.arange(len(c)); kk = k - lo_i
    col = np.where(c >= o, UP, DN)
    ax.vlines(x, l, h, color=col, linewidth=0.6); ax.bar(x, np.abs(c - o) + 1e-12, bottom=np.minimum(o, c), color=col, width=0.7)
    cc = b["c"].to_numpy()
    e20, e50 = E.ema(cc, 20)[lo_i:hi_i + 1], E.ema(cc, 50)[lo_i:hi_i + 1]
    ax.plot(x, e20, color="#d97757", lw=0.7); ax.plot(x, e50, color="#8a8780", lw=0.7)
    entry = float(b["c"].to_numpy()[k]); R = tr["stop_pct"] * entry; L = tr["long"]
    stop = entry - R if L else entry + R; m = 2 if tr["exit"] == "tp2" else 3
    tgt = None if tr["exit"] == "추적" else (entry + m * R if L else entry - m * R)
    ymin, ymax = min(l.min(), stop), max(h.max(), tgt or entry)
    pad = (ymax - ymin) * 0.06
    for px, name in lv:
        if ymin - pad <= px <= ymax + pad:
            ax.axhline(px, xmin=0, xmax=(kk + 0.5) / len(x), color=("#c8a24a" if "전주" in name else "#6f6d68"), lw=0.6, ls="--" if "스윙" in name else "-")
    ax.hlines(entry, kk, len(x) - 1, color="#e0e0e0", lw=0.8); ax.hlines(stop, kk, len(x) - 1, color="#ff7a45", lw=0.8)
    if tgt: ax.hlines(tgt, kk, len(x) - 1, color="#37cfa3", lw=0.8)
    ax.axvline(kk, color="#444", lw=0.6)
    ax.set_ylim(ymin - pad, ymax + pad); ax.set_xlim(-1, len(x))
    ax.set_facecolor(BG); ax.tick_params(colors=INK, labelsize=5); [s.set_color("#2a2a2a") for s in ax.spines.values()]
    day = np.datetime64(int(tr["t"]), "us").astype("datetime64[D]")
    ax.set_title(f"{tr['sym']} {day} {tf_label} · {tr['net']:+.2f}R", color=("#37cfa3" if tr["net"] > 0 else "#ff7a45"), fontsize=6.5)
    ax.set_xticks([])


def main():
    want = sys.argv[1:] or None
    cat = [s for s in json.load(open(os.path.join(E.ROOT, "data", "research_v3", "signal_catalog.json"), encoding="utf-8"))["signals"] if s.get("included")]
    os.makedirs(OUT, exist_ok=True)
    bars = {}
    for sig in cat:
        if want and sig["id"] not in want:
            continue
        d = trades_for(sig)
        if d.height < 24:
            continue
        rng = np.random.default_rng(7)
        win = d.filter(pl.col("net") > 0).to_dicts(); los = d.filter(pl.col("net") <= 0).to_dicts()
        pick = [win[i] for i in rng.choice(len(win), min(12, len(win)), replace=False)] + [los[i] for i in rng.choice(len(los), min(12, len(los)), replace=False)]
        fig, axs = plt.subplots(4, 6, figsize=(18, 10), facecolor=BG)
        for ax, tr in zip(axs.flat, pick):
            if tr["sym"] not in bars:
                m1 = E.load_1m(tr["sym"]); bars[tr["sym"]] = (E.resample(m1, 240), E.resample(m1, 1440))
            b4, d1 = bars[tr["sym"]]
            b = b4 if sig["tf"] == "4H" else d1
            ct = b["close_t"].to_numpy(); k = int(np.searchsorted(ct, tr["t"], side="right") - 1)
            k4 = int(np.searchsorted(b4["close_t"].to_numpy(), tr["t"], side="right") - 1)
            lv = levels_at(b4, k4) if sig["tf"] == "4H" else [(p, n) for p, n in levels_at(b4, k4) if "전주" in n]
            draw(ax, b, k, tr, lv, sig["tf"])
        for ax in list(axs.flat)[len(pick):]:
            ax.axis("off")
        fig.suptitle(f"{sig['name']} {sig['tf']} {sig['dir']} — 윗 두 줄 = 이긴 거래, 아래 두 줄 = 진 거래 · 흰 = 진입, 주황 = 손절, 초록 = 목표 · 점선 = 스윙 고저, 금색 = 전주 고저 (신호 시점에 보이던 것)",
                     color="#e0e0e0", fontsize=10)
        fig.tight_layout(rect=(0, 0, 1, 0.96))
        name = sig["id"].replace("|", "_")
        fig.savefig(os.path.join(OUT, f"{name}.png"), dpi=110, facecolor=BG); plt.close(fig)
        print("saved", name, d.height)


if __name__ == "__main__":
    main()
