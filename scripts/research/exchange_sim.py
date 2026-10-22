"""Exchange-faithful replay of the adopted portfolio (2026-10-22, 정민님 "같은 종목은 2배였다가 5배로 추가 진입하면 합쳐서
한 포지션 — 제대로 해봐"). Binance USDⓈ-M rules modeled:
  · hedge mode: per symbol at most one LONG and one SHORT position; every entry on a side merges into it (quantity adds,
    entry = quantity-weighted average). Each signal's stop / target is a reduce-only order for that signal's quantity
    (the research exits, unchanged), so P&L per signal is as before — what changes is margin and liquidation.
  · leverage is one setting per symbol (BTC ≤ 20×, alts ≤ 10×), applied to the whole position.
  · ISOLATED: position margin = Σ entry notional / leverage (+ optional top-up); liquidation when the 1m adverse price
    makes (unrealized loss) ≥ margin − maintenance (0.4 % BTC/ETH, 0.5 % alts of notional, tier 1 — # unverified initial,
    Binance tier-1 MMR order of magnitude). A liquidated side loses its margin; its open signals are gone.
  · CROSS: one wallet; liquidation when wallet equity (balance + all unrealized) ≤ total maintenance. Checked per 1m bar.
Variants: ISO_MAX (isolated at max leverage, no top-up), ISO_FIT (leverage per symbol low enough that every open
signal's stop sits inside the liquidation distance — chosen at each entry from the farthest stop: lev = floor(1/(stop+mmr+0.5 %))),
CROSS (cross margin at max leverage). Sizing, signals, exits = terdien_combo rows (k = 1.4). Output: equity, max drawdown,
liquidations, peak margin / equity."""
import os, sys
import numpy as np, polars as pl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import combo_lab as C
import edge_scan as E
import terdien_combo as T

MMR = {"BTC": 0.004, "ETH": 0.004, "SOL": 0.005, "XRP": 0.005}
SLIP = 0.0005


def bars(window):
    E.START, E.END = ("2023-01-01", "2025-03-27") if not window else ("2026-05-15", "2026-10-21")
    out = {}
    for s in ("BTC", "ETH", "SOL", "XRP"):
        m = E.load_1m(s)
        out[s] = {k: m[k].to_numpy() for k in ("t", "o", "h", "l", "c")}
    return out


def replay(rows, B, risk, mode):
    """Minute-stepped replay. Each leg: entry at its t (1m open), exits at its research t_exit with its research net R."""
    legs = sorted([dict(r) for r in rows if r["sl"] in risk], key=lambda r: r["t"])
    for r in legs:
        a = B[r["sym"]]; i = min(int(np.searchsorted(a["t"], r["t"])), len(a["t"]) - 1); r["i0"] = i; r["px"] = float(a["o"][i])
        r["i1"] = min(int(np.searchsorted(a["t"], r["t_exit"])), len(a["t"]) - 1)
    # timeline of minute indices per symbol is separate; walk events in time and check liquidation between events per side
    ev = sorted([(r["t"], 1, j) for j, r in enumerate(legs)] + [(r["t_exit"], 0, j) for j, r in enumerate(legs)])
    eq = peak = 1.0; mdd = 0.0; liq = 0; pk_m = 0.0; opn = {}  # leg index → dict(qty, amt, margin)
    last_t = {s: B[s]["t"][0] for s in B}; prev_t = [min(B[s]["t"][0] for s in B)]

    def side_state(s, L):
        ls = [(j, o) for j, o in opn.items() if legs[j]["sym"] == s and legs[j]["long"] == L]
        q = sum(o["qty"] for _, o in ls); m = sum(o["margin"] for _, o in ls)
        ent = sum(o["qty"] * legs[j]["px"] for j, o in ls) / q if q else 0.0
        return ls, q, m, ent

    def check_liq(t_to):
        nonlocal eq, liq
        for s in B:
            a = B[s]; i0 = int(np.searchsorted(a["t"], last_t[s])); i1 = int(np.searchsorted(a["t"], t_to))
            last_t[s] = t_to
            if i1 <= i0:
                continue
            for L in (True, False):
                ls, q, m, ent = side_state(s, L)
                if not ls:
                    continue
                worst = a["l"][i0:i1].min() if L else a["h"][i0:i1].max()
                loss = (ent - worst) * q if L else (worst - ent) * q
                if mode != "CROSS" and loss >= m - MMR[s] * q * worst:
                    liq += 1; eq = max(1e-9, eq - m)  # isolated: the side's margin is lost, its signals are gone
                    for j, _ in ls:
                        opn.pop(j)
        if mode == "CROSS" and opn:  # wallet: balance + every side's worst unrealized in this interval (all at once — conservative) vs maintenance
            u = 0.0; mm = 0.0
            for s in B:
                a = B[s]; i0 = int(np.searchsorted(a["t"], prev_t[0])); i1 = int(np.searchsorted(a["t"], t_to))
                if i1 <= i0:
                    i1 = i0 + 1
                for L in (True, False):
                    ls, q, m, ent = side_state(s, L)
                    if not ls:
                        continue
                    worst = a["l"][i0:i1].min() if L else a["h"][i0:i1].max()
                    u += (worst - ent) * q if L else (ent - worst) * q; mm += MMR[s] * q * worst
            if eq + u <= mm:
                liq += 1; eq = 1e-9; opn.clear()
        prev_t[0] = t_to

    for t, k, j in ev:
        check_liq(t)
        r = legs[j]
        if k == 1:
            w = float(np.clip(1 + 2 * r["z"], 0, 10)) if r["sl"].startswith("A") else 1.0
            if r.get("wmul") is not None:  # 물량 배수(TIDE·겹침 배분) — portfolio_eval.sim_rows 와 같은 규칙
                w *= float(r["wmul"])
            amt = eq * risk[r["sl"]] * w
            if amt <= 0:
                continue
            notional = amt / r["stop_pct"]; qty = notional / r["px"]; lev = C.CAP[r["sym"]]
            if mode == "ISO_FIT":  # the symbol's leverage must keep every open stop (and this one) inside liquidation
                far = max([r["stop_pct"]] + [legs[i]["stop_pct"] for i in opn if legs[i]["sym"] == r["sym"]])
                lev = max(1.0, min(lev, np.floor(1 / (far + MMR[r["sym"]] + 0.005))))
                for i, o in opn.items():  # one leverage per symbol → existing legs re-margined at the new setting
                    if legs[i]["sym"] == r["sym"]:
                        o["margin"] = o["qty"] * legs[i]["px"] / lev
            margin = notional / lev
            used = sum(o["margin"] for o in opn.values())
            if used + margin > eq:  # wallet cannot fund it → cut to what fits
                f = max(0.0, (eq - used) / margin)
                if f <= 0:
                    continue
                amt *= f; qty *= f; margin *= f
            opn[j] = dict(qty=qty, amt=amt, margin=margin); pk_m = max(pk_m, (used + margin) / eq)
        elif j in opn:
            o = opn.pop(j); eq = max(1e-9, eq + o["amt"] * r["net"]); peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
    return eq, mdd, liq, pk_m


if __name__ == "__main__":
    za, zs = T.zmap_a(), T.zmap_sig("_cftc")
    rows = T.build("", za, zs); rows26 = T.build("_2026", za, zs)
    B, B26 = bars(""), bars("_2026")
    k = float(os.environ.get("XK", "1.4")); risk = {a: v * k for a, v in T.RISK.items()}
    print("기존 계산(신호별 독립, 청산 무시):", [round(x, 3) for x in C.sim_capped([r for r in rows if r["sl"] in T.RISK], risk)])
    for mode in ("ISO_MAX", "ISO_FIT", "CROSS"):
        e, m, lq, pm = replay(rows, B, risk, mode); e2, m2, lq2, pm2 = replay(rows26, B26, risk, mode)
        print(f"{mode:8s} 학습 안 쓴 구간 {(e - 1) * 100:,.0f}% 낙폭 {m * 100:.0f}% 강제청산 {lq}건 최대 증거금 {pm:.2f} | 2026 {(e2 - 1) * 100:,.0f}% 낙폭 {m2 * 100:.0f}% 강제청산 {lq2}건")
