"""Desk signal catalog (2026-10-21, 정민님 "건수 적어도 근거 있는 신호는 남겨서 차트에 표시, 승률과 함께").
Pre-registered inclusion: mean net R > 0 in all three windows — discovery 2022-08..2023-12, validation
2024-01..2025-03-26, one-shot 2026-05-15..10-19 — with at least 5 trades in each. Rare signals stay.
Sources: pattern_lab (22 chart patterns; per pattern × TF × direction the cell with the best worst-window
mean is kept), sleeves (pistol continuation, daily trend long), the A trend signals per kind
(score_wf_oos 2023-02.. and final_2026_trades). Output: data/research_v3/signal_catalog.json, read by
scripts/ops/crypto_signal_marks.py. Statistics only; the bot does not use these signals."""
import json, os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
SPLIT, END = US("2024-01-01"), US("2025-03-26")
OUT = os.path.join(E.ROOT, "data", "research_v3", "signal_catalog.json")
EXIT_KO = {"tp2": "2R 익절", "tp3": "3R 익절", "추적": "1R 후 본절·1R 계단 추적"}
STOP_KO = {"STRUCT": "패턴 무효화 지점", "ATR2": "2ATR"}
A_KO = {"DON20": "20봉 채널 돌파", "VOLBRK": "변동성 돌파", "SUPERTREND": "슈퍼트렌드 전환", "MA": "이평선 돌파", "PISTOL": "권총차트"}


def st(x):
    x = np.asarray(x, float)
    return dict(n=int(len(x)), win=float((x > 0).mean()) if len(x) else None, r=float(x.mean()) if len(x) else None)


def window(df, tcol="t"):
    return {"앞": df.filter(pl.col(tcol) < SPLIT), "뒤": df.filter((pl.col(tcol) >= SPLIT) & (pl.col(tcol) < END))}


def keep(stats):
    return all(stats[w]["n"] >= 5 and stats[w]["r"] is not None and stats[w]["r"] > 0 for w in ("앞", "뒤", "2026"))


def main():
    out = []
    P = pl.read_parquet(os.path.join(E.OUT, "pattern_lab.parquet")); P26 = pl.read_parquet(os.path.join(E.OUT, "pattern_lab_2026.parquet"))
    years = (np.datetime64("2025-03-26") - np.datetime64("2022-08-01")).astype(int) / 365
    for (tf, pat, d), g in P.group_by(["tf", "pattern", "dir"]):
        best = None
        for (stop, ex), c in g.group_by(["stop", "exit"]):
            w = window(c); c26 = P26.filter((pl.col("tf") == tf) & (pl.col("pattern") == pat) & (pl.col("dir") == d) & (pl.col("stop") == stop) & (pl.col("exit") == ex))
            s = {k: st(v["net"].to_numpy()) for k, v in w.items()}; s["2026"] = st(c26["net"].to_numpy())
            if keep(s):
                worst = min(s[k]["r"] for k in ("앞", "뒤", "2026"))
                if best is None or worst > best[0]:
                    best = (worst, stop, ex, s, c.height)
        if best:
            worst, stop, ex, s, n = best
            out.append(dict(id=f"{pat}|{tf}|{d}", src="pattern", pattern=pat, tf=tf, dir=d, stop=stop, exit=ex,
                            name=pat, rule=f"{tf} · {d} · 손절 {STOP_KO[stop]} · {EXIT_KO[ex]}", stats=s, per_year=n / years / 4))
    S = pl.read_parquet(os.path.join(E.OUT, "sleeves.parquet")); S26 = pl.read_parquet(os.path.join(E.OUT, "sleeves_2026.parquet"))
    for sl, name, tf, d in (("PIS_LONG", "권총차트(지속)", "4H", "롱"), ("D1_LONG", "일봉 20일 돌파", "1D", "롱")):
        c = S.filter(pl.col("sl") == sl); w = window(c)
        s = {k: st(v["net"].to_numpy()) for k, v in w.items()}; s["2026"] = st(S26.filter(pl.col("sl") == sl)["net"].to_numpy())
        out.append(dict(id=f"{sl}", src="sleeve", pattern=sl, tf=tf, dir=d, stop="ATR2", exit="tp3", name=name,
                        rule=f"{tf} · {d} · 손절 2ATR · 3R 익절", stats=s, per_year=c.height / years / 4, included=keep(s)))
    PS = S.filter(pl.col("sl") == "PIS").filter(~pl.col("long")); PS26 = S26.filter((pl.col("sl") == "PIS") & ~pl.col("long"))
    s = {k: st(v["net"].to_numpy()) for k, v in window(PS).items()}; s["2026"] = st(PS26["net"].to_numpy())
    out.append(dict(id="PIS_SHORT", src="sleeve", pattern="PIS_SHORT", tf="4H", dir="숏", stop="ATR2", exit="tp3", name="권총차트(지속)",
                    rule="4H · 숏 · 손절 2ATR · 3R 익절", stats=s, per_year=PS.height / years / 4, included=keep(s)))
    A = pl.read_parquet(os.path.join(E.OUT, "score_wf_oos.parquet")); A26 = pl.read_parquet(os.path.join(E.OUT, "final_2026_trades.parquet"))
    a_years = (np.datetime64("2025-03-26") - np.datetime64("2023-02-01")).astype(int) / 365
    for sig, g in A.group_by("signal"):
        sig = sig[0] if isinstance(sig, tuple) else sig
        for d, dl in (("롱", True), ("숏", False)):
            c = g.filter(pl.col("long") == dl); w = window(c)
            s = {k: st(v["net"].to_numpy()) for k, v in w.items()}
            s["2026"] = st(A26.filter((pl.col("signal") == sig) & (pl.col("long").cast(pl.Boolean) == dl))["net"].to_numpy())
            out.append(dict(id=f"A|{sig}|{d}", src="A", pattern=sig, tf="4H", dir=d, stop="ATR2", exit="tp3", name=f"A안 {A_KO.get(sig, sig)}",
                            rule="4H · 손절 2ATR · 3R 익절 · 물량은 A안 점수", stats=s, per_year=c.height / a_years / 4, included=keep(s)))
    for o in out:
        o.setdefault("included", True)
    # 2026-10-21 차트 비교 연구(signal_mgmt.py): 계열 손절 규칙 + 3R 익절로 성적을 다시 계산하고 포함 여부도 그 성적으로 정한다
    M = pl.concat([pl.read_parquet(os.path.join(E.OUT, "signal_mgmt.parquet")), pl.read_parquet(os.path.join(E.OUT, "signal_mgmt_2026.parquet"))])
    for o in out:
        cross = o["pattern"] == "골든데드크로스"
        g = M.filter((pl.col("id") == o["id"]) & (pl.col("stop") == ("ATR2" if cross else "BASE")) & (pl.col("mode") == "TP3"))
        if g.height == 0:
            continue
        o["stats"] = {w: st(g.filter(pl.col("window") == w)["first"].to_numpy()) for w in ("앞", "뒤", "2026")}
        o["stop_rule"] = "ATR2" if cross else "BASE"
        o["rule"] = f"{o['tf']} · {o['dir']} · 손절 {'2ATR' if cross else '박스 바닥(직전 10봉 극단 ∓0.25ATR, 1~4ATR)'} · 3R 익절"
        o["per_year"] = g.filter(pl.col("window") != "2026").height / years / 4
        o["included"] = keep(o["stats"])
    out.sort(key=lambda o: (not o["included"], -(min(o["stats"][k]["r"] or -9 for k in ("앞", "뒤", "2026")))))
    doc = dict(generated="2026-10-21", windows={"앞": "2022-08-01~2023-12-31", "뒤": "2024-01-01~2025-03-26", "2026": "2026-05-15~2026-10-19"},
               rule="세 구간 모두 평균 R > 0, 구간마다 5건 이상 · 계열 손절(교차 = 2ATR, 구조 돌파 = 박스 바닥) + 3R 익절 · 수수료·슬리피지·펀딩 반영 · 봇 미사용",
               note="A안 앞 구간은 학습 안 쓴 2023-02부터. 패턴은 22종 × 손절 2 × 익절 3 중 최악 구간이 가장 나은 칸.",
               signals=out)
    json.dump(doc, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for o in out:
        s = o["stats"]
        print(f"{'O' if o['included'] else 'x'} {o['name']:14s} {o['tf']} {o['dir']} | " + " | ".join(
            f"{k} n={s[k]['n']} 승률 {s[k]['win'] or 0:.0%} {s[k]['r'] or 0:+.2f}R" for k in ("앞", "뒤", "2026")) + f" | 연 {o['per_year']:.1f}회/심볼")


if __name__ == "__main__":
    main()
