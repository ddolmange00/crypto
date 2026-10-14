"""V5 (read-only): CORE-only. BULL->LONG / BEAR->SHORT / RANGE->CASH. No tactical, no harvest.
Entries A/B/C x Exits EXIT-1(regime-hold)/EXIT-2(ATR trail) = 6 combos, 1x full-equity.
Rule: signal confirmed at candle t CLOSE -> executed at candle t+1 OPEN. No exceptions.
Thresholds use data <= t-1 where self-reference possible (C: rolling windows exclude t).
"""
import glob, json, math, statistics, sys, zipfile

DS = sorted(glob.glob(r"data/replay/datasets/BTCUSDT_2021-08-01_2026-07-30_*/daily/klines/BTCUSDT/4h/*.zip"))
TS, O, H, L, C = [], [], [], [], []
for f in DS:
    z = zipfile.ZipFile(f)
    for n in z.namelist():
        for line in z.read(n).decode().splitlines():
            p = line.split(",")
            if not p[0].strip().isdigit():
                continue
            TS.append(int(p[0])); O.append(float(p[1])); H.append(float(p[2]))
            L.append(float(p[3])); C.append(float(p[4]))
N = len(C)

def ema(xs, n):
    k = 2/(n+1); out = [0.0]*len(xs); e = xs[0]
    for i, x in enumerate(xs):
        e = x if i == 0 else x*k + e*(1-k)
        out[i] = e
    return out

def wilder(h, l, c, n=14):
    TR = [0.0]*N; P = [0.0]*N; M = [0.0]*N
    for i in range(N):
        if i == 0: TR[i] = h[i]-l[i]; continue
        TR[i] = max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1]))
        up, dn = h[i]-h[i-1], l[i-1]-l[i]
        P[i] = up if up > dn and up > 0 else 0.0
        M[i] = dn if dn > up and dn > 0 else 0.0
    atr = [0.0]*N; dx = [0.0]*N; adx = [0.0]*N
    a = sum(TR[:n])/n; pp = sum(P[:n])/n; mm = sum(M[:n])/n
    atr[n-1] = a; p0, m0 = pp, mm
    for i in range(n, N):
        a = (a*(n-1)+TR[i])/n; p0 = (p0*(n-1)+P[i])/n; m0 = (m0*(n-1)+M[i])/n
        atr[i] = a
        d = p0+m0
        dx[i] = 100*abs(p0-m0)/d if d > 0 else 0.0
    adx[2*n-2] = sum(dx[n-1:2*n-1])/n
    for i in range(2*n-1, N):
        adx[i] = (adx[i-1]*(n-1)+dx[i])/n
    return atr, adx

E20 = ema(C, 20); E50 = ema(C, 50)
ATR, ADX = wilder(H, L, C)
FEE = 0.0005
ADX_THR = 20.0
SLOPE_LB = 6
BO_N = 50
TRAIL_ATR = 2.0
START = 200

def regime(i):
    bull = E20[i] > E50[i] and (E50[i]-E50[i-SLOPE_LB]) > 0 and ADX[i] >= ADX_THR
    bear = E20[i] < E50[i] and (E50[i]-E50[i-SLOPE_LB]) < 0 and ADX[i] >= ADX_THR
    return "BULL" if bull else ("BEAR" if bear else "RANGE")

RG = [regime(i) if i >= START else "WARM" for i in range(N)]

def run(entry, exitm, i0, i1, longonly=False):
    cash = 100.0
    pos = None  # (side, entry_idx_exec, entry_px, ereg, peak, esig)
    pend_entry = None  # (side, signal_idx)
    pend_exit = None   # reason
    trades = []  # (side, ereg, sig_idx, exec_idx, exit_idx, exit_px_entry_based..., pnl_pct, hold)
    ignored = 0
    curve = []
    peak = cash; maxdd = 0.0
    # precompute signals (close-based, causal)
    for i in range(max(i0, START), i1):
        # 1) execute pending at OPEN[i]
        if pend_exit and pos:
            side, ei, epx, ereg, pk, esig = pos
            xpx = O[i]
            ret = (xpx-epx)/epx*(1 if side == "L" else -1)
            ret -= FEE  # exit fee approx on notional
            cash = cash*(1+ret)
            trades.append({"side": side, "ereg": ereg, "sig": pend_exit[1],
                           "exec": ei, "esig": esig, "exit": i, "ret": ret, "hold": i-ei,
                           "reason": pend_exit[0]})
            pos = None; pend_exit = None
        if pend_entry and not pos:
            side, si = pend_entry
            xpx = O[i]
            if xpx > 0:
                pos = (side, i, xpx, RG[si], xpx, si)
            pend_entry = None
        # 2) mark
        if pos:
            side, ei, epx, ereg, pk, esig = pos
            mtm = (C[i]-epx)/epx*(1 if side == "L" else -1)
            eq = cash*(1+mtm)
        else:
            eq = cash
        peak = max(peak, eq)
        maxdd = max(maxdd, (peak-eq)/peak if peak else 0)
        if i % 6 == 0:
            curve.append((TS[i], eq))
        if pos or pend_entry or pend_exit:
            pass
        # 3) signals at CLOSE[i] (schedule for i+1)
        if i+1 >= i1:
            continue
        side, ei, epx, ereg, pk, esig = pos if pos else (None,)*6
        if pos and not pend_exit:
            if exitm == "E1":
                aligned = (side == "L" and RG[i] == "BULL") or (side == "S" and RG[i] == "BEAR")
                if not aligned:
                    pend_exit = ("REGIME", i)
            else:  # E2 trailing on H/L extremes, breach vs close-ATR
                if side == "L":
                    pk = max(pk, H[i])
                    pos = (side, ei, epx, ereg, pk, esig)
                    if L[i] < pk - TRAIL_ATR*ATR[i]:
                        pend_exit = ("TRAIL", i)
                else:
                    pk = min(pk, L[i])
                    pos = (side, ei, epx, ereg, pk, esig)
                    if H[i] > pk + TRAIL_ATR*ATR[i]:
                        pend_exit = ("TRAIL", i)
        if (not pos or pend_exit) and not pend_entry:
            sig = None
            if entry == "A":
                if RG[i] == "BULL" and RG[i-1] != "BULL":
                    sig = "L"
                elif RG[i] == "BEAR" and RG[i-1] != "BEAR" and not longonly:
                    sig = "S"
            elif entry == "B":
                if RG[i] == "BULL" and C[i-1] <= E20[i-1] and C[i] > E20[i]:
                    sig = "L"
                elif RG[i] == "BEAR" and C[i-1] >= E20[i-1] and C[i] < E20[i] and not longonly:
                    sig = "S"
            else:  # C breakout vs t-1 window extremes (excludes candle i)
                if RG[i] == "BULL" and C[i] > max(H[i-BO_N:i]):
                    sig = "L"
                elif RG[i] == "BEAR" and C[i] < min(L[i-BO_N:i]) and not longonly:
                    sig = "S"
            if sig:
                pend_entry = (sig, i)
        elif pos and not pend_exit:
            # opposite fresh signal while holding -> ignore (flat-only rule)
            if entry == "A":
                opp = (pos[0] == "L" and RG[i] == "BEAR" and RG[i-1] != "BEAR") or \
                      (pos[0] == "S" and RG[i] == "BULL" and RG[i-1] != "BULL")
                if opp: ignored += 1
    # settle at last close
    if pos:
        side, ei, epx, ereg, pk, esig = pos
        ret = (C[i1-1]-epx)/epx*(1 if side == "L" else -1) - FEE
        cash = cash*(1+ret)
        trades.append({"side": side, "ereg": ereg, "sig": ei, "exec": ei, "esig": esig,
                       "exit": i1-1, "ret": ret, "hold": i1-1-ei, "reason": "SETTLE"})
    return {"cash": cash, "trades": trades, "maxdd": maxdd, "curve": curve, "ignored": ignored}

def summarize(r, i0, i1):
    eq0 = 100.0; eqT = r["cash"]
    yrs = (TS[i1-1]-TS[i0])/1000/86400/365.25
    t = r["trades"]; n = len(t)
    w = [x for x in t if x["ret"] > 0]; l = [x for x in t if x["ret"] <= 0]
    aw = sum(x["ret"] for x in w)/len(w) if w else 0
    al = -sum(x["ret"] for x in l)/len(l) if l else 0
    wr = len(w)/n if n else 0
    holds = sorted(x["hold"] for x in t)
    med = holds[len(holds)//2]*4/24 if holds else 0
    avg = sum(holds)/len(holds)*4/24 if holds else 0
    by = {}
    for x in t:
        by.setdefault("BULL", 0.0); by.setdefault("BEAR", 0.0); by.setdefault("RANGE", 0.0)
        # attribute by regime prevailing at exit? use entry regime (disclosed)
        by[x["ereg"]] += x["ret"]*100/100  # in trade-return units; scale below
    # regime pnl in equity points: recompute approx via compounding is complex; report counts+avg instead
    rg = {}
    for R in ("BULL", "BEAR", "RANGE"):
        e = [x for x in t if x["ereg"] == R]
        rg[R] = {"n": len(e), "sumret": round(sum(x["ret"] for x in e), 4)}
    return {"eqT": round(eqT,2), "mult": round(eqT/eq0,4),
            "cagr": round((eqT/eq0)**(1/yrs)-1 if eqT>0 else -1, 4),
            "maxDD": round(r["maxdd"],4), "n": n,
            "bull_n": sum(1 for x in t if x["side"]=="L"),
            "bear_n": sum(1 for x in t if x["side"]=="S"),
            "avgHold_d": round(avg,1), "medHold_d": round(med,1),
            "longPnL": round(sum(x["ret"] for x in t if x["side"]=="L")*100,2),
            "shortPnL": round(sum(x["ret"] for x in t if x["side"]=="S")*100,2),
            "winrate": round(wr,3), "avgW": round(aw*100,3), "avgL": round(al*100,3),
            "payoff": round(aw/al,3) if al else None,
            "expectancy": round((wr*aw-(1-wr)*al)*100,4),
            "regime": rg, "ignored": r["ignored"],
            "reasons": {k: sum(1 for x in t if x["reason"]==k) for k in set(x["reason"] for x in t)}}

def bench(mode, i0, i1):
    cash = 100.0; pos = None; pend = None; pexit = False; peak = cash; maxdd = 0.0; n = 0
    for i in range(max(i0, START), i1):
        if pexit and pos:
            s, epx = pos
            cash = cash*(1+(O[i]-epx)/epx*(1 if s=="L" else -1)-FEE)
            pos = None; pexit = False
        if pend and not pos:
            pos = (pend, O[i]); pend = None; n += 1
        if pos:
            s, epx = pos
            eq = cash*(1+(C[i]-epx)/epx*(1 if s=="L" else -1))
        else:
            eq = cash
        peak = max(peak, eq); maxdd = max(maxdd, (peak-eq)/peak if peak else 0)
        if i+1 >= i1: continue
        want = "L" if E20[i] > E50[i] else ("S" if mode == "LS" else None)
        if pos and not pexit and pos[0] != want:
            pexit = True
        if not pos and not pexit and want:
            pend = want
    if pos:
        s, epx = pos
        cash = cash*(1+(C[i1-1]-epx)/epx*(1 if s=="L" else -1)-FEE)
    yrs = (TS[i1-1]-TS[i0])/1000/86400/365.25
    return {"eqT": round(cash,2), "mult": round(cash/100,4),
            "cagr": round((cash/100)**(1/yrs)-1,4), "maxDD": round(maxdd,4), "entries": n}

if __name__ == "__main__":
    LSPAN = N-START
    S1, S2 = START+int(LSPAN*0.6), START+int(LSPAN*0.8)
    splits = {"TRAIN": (START,S1), "VAL": (S1,S2), "TEST": (S2,N)}
    out = {"combos": {}, "bench": {}, "audit": {}}
    for e in ("A","B","C"):
        for x in ("E1","E2"):
            r = run(e, x, START, N)
            s = summarize(r, START, N)
            s["splits"] = {}
            for name,(a,b) in splits.items():
                rr = run(e, x, a, b)
                s["splits"][name] = summarize(rr, a, b)
            out["combos"][f"{e}-{x}"] = s
    for m in ("LC","LS"):
        out["bench"][m] = {"full": bench(m, START, N)}
        for name,(a,b) in splits.items():
            out["bench"][m][name] = bench(m, a, b)
    a, b = C[START], C[N-1]
    yrs = (TS[N-1]-TS[START])/1000/86400/365.25
    pk, md = a, 0.0
    for i in range(START, N):
        pk = max(pk, C[i]); md = max(md, (pk-C[i])/pk)
    out["bench"]["BH"] = {"mult": round(b/a,4), "cagr": round((b/a)**(1/yrs)-1,4), "maxDD": round(md,4)}
    # lookahead audit: every execution index == signal index + 1; thresholds exclude signal candle
    bad = 0; checked = 0
    for e in ("A","B","C"):
        for x in ("E1","E2"):
            r = run(e, x, START, N)
            for t in r["trades"]:
                if t["reason"] == "SETTLE": continue
                checked += 2
                if t["exec"] != t["esig"]+1: bad += 1
                if t["exit"] != t["sig"]+1: bad += 1
    out["audit"] = {"checks": checked, "violations": bad,
                    "note": "C thresholds use H/L[t-50:t] (excludes t); EMA/ADX recursive causal; warmup 200"}
    print(json.dumps(out, indent=1))
