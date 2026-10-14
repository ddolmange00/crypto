"""V5.1 (read-only): C-E1 LONG-ONLY vs C-E1 L/S vs EMA-LC vs B&H. No tuning.
VAL attribution only (no rule changes). TEST treated as contaminated after this."""
import json, sys
from collections import defaultdict
from datetime import datetime, timezone
sys.path.insert(0, "C:/Users/ddolm/AppData/Local/Temp/opencode")
from v5_main import run, summarize, bench, RG, TS, C, N, START

LSPAN = N-START
S1, S2 = START+int(LSPAN*0.6), START+int(LSPAN*0.8)
splits = {"TRAIN": (START, S1), "VAL": (S1, S2), "TEST": (S2, N)}
d = lambda t: datetime.fromtimestamp(t/1000, tz=timezone.utc).strftime("%Y-%m-%d")

out = {"splits": {k: (d(TS[a]), d(TS[b-1])) for k, (a, b) in splits.items()}, "compare": {}}
runs = {}
runs["C-E1 LONG-ONLY"] = run("C", "E1", START, N, True)
runs["C-E1 LONG/SHORT"] = run("C", "E1", START, N, False)
for name, r in runs.items():
    s = summarize(r, START, N)
    s["splits"] = {nm: summarize(run("C", "E1", a, b, name.endswith("ONLY")), a, b)
                   for nm, (a, b) in splits.items()}
    out["compare"][name] = s
out["compare"]["EMA-LC"] = {"full": bench("LC", START, N),
                            "splits": {nm: bench("LC", a, b) for nm, (a, b) in splits.items()}}
a, b = C[START], C[N-1]
yrs = (TS[N-1]-TS[START])/1000/86400/365.25
pk, md = a, 0.0
for i in range(START, N):
    pk = max(pk, C[i]); md = max(md, (pk-C[i])/pk)
out["compare"]["BTC-BH"] = {"full": {"mult": round(b/a, 4), "maxDD": round(md, 4)}}

# VAL attribution on LONG-ONLY (analysis only)
r = runs["C-E1 LONG-ONLY"]
a, b = splits["VAL"]
vtr = [t for t in r["trades"] if a <= t["exit"] < b]
monthly = defaultdict(lambda: [0, 0.0])
for t in vtr:
    m = d(TS[t["exit"]])[:7]
    monthly[m][0] += 1; monthly[m][1] += t["ret"]*100
worst = sorted(vtr, key=lambda t: t["ret"])[:10]
out["VAL_attr"] = {
    "n": len(vtr), "sumret": round(sum(t["ret"]*100 for t in vtr), 2),
    "monthly": {m: {"n": v[0], "sumret": round(v[1], 2)} for m, v in sorted(monthly.items())},
    "worst10": [{"exit": d(TS[t["exit"]]), "ret": round(t["ret"]*100, 2),
                 "ereg": t["ereg"], "exit_regime": RG[t["exit"]],
                 "hold_d": round(t["hold"]*4/24, 1), "reason": t["reason"]} for t in worst],
    "reasons": {k: sum(1 for t in vtr if t["reason"] == k) for k in set(t["reason"] for t in vtr)},
    "exit_regime": {k: sum(1 for t in vtr if RG[t["exit"]] == k) for k in ("BULL", "BEAR", "RANGE")},
}
print(json.dumps(out, indent=1))
