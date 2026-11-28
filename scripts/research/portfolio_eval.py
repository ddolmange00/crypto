"""공용 포트폴리오 평가기 (2026-10-22) — 연구 스크립트들이 공유한다.

기록(+16,328%)을 만든 평가 조건을 그대로 고정한다:
  - combo_lab.sim_capped 와 동일한 계산(고립 증거금 BTC 20× / 알트 10×, 진입 시 증거금 cut-to-fit,
    낙폭 상한 50 %, k 스윕). 행마다 'wmul' 이 있으면 물량에 곱한다(0 도 정상값).
  - 창: 학습 안 쓴 2023-02-01..2025-03-26 · 2026 창 2026-05-15..2026-10-19.
  - 평가기의 정합성: sim_rows(wmul=1) == combo_lab.sim_capped 를 assert 로 확인.

2026-10-25 보정(검수 S1-3·S1-4·S1-5, 정민님 "연구할 때 사용되는 모든 데이터들이 완벽하게 … 계산"):
  - sim_book: sim_rows 와 같은 물량 규칙 + ① 1분봉 시가평가 낙폭(열린 포지션의 미실현 손실 포함, 봉 안 불리한 가격)
    ② 용량 상한(직전 20일 평균 거래대금의 LIQ_CAP, 시작 자본 E0 기준 명목) ③ 종목당 1포지션(열려 있으면 새 진입 건너뜀).
    낙폭 상한으로 배율을 고를 때는 frontier_book(시가평가 낙폭)을 쓴다. sim_rows 는 옛 결과 재현용으로 그대로 둔다.
  - block_bootstrap: 뽑은 블록을 원래 시각이 아니라 j번째 자리의 시각으로 옮겨 이어 붙인다(같은 블록이 두 번 뽑혀도
    동시 포지션이 되지 않는다).

사용: py -3.12 scripts/research/portfolio_eval.py check
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from combo_lab import CAP, sim_capped
import edge_scan as E

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
H = 3600 * 10**6
DAY = 24 * H
DD_CAP = 0.5
KS = np.round(np.arange(0.2, 4.01, 0.1), 2)
RISK_BASE = {"A_TP3": 0.01, "ASIG": 0.01, "H1SIG": 0.005, "SHU": 0.01}
BOOT_N = 400
SEED = 20261022
E0 = 10_000.0  # 시작 자본 USDT — STRATEGY.md 섀도우 초기 자산(account.shadow_equity_init)
LIQ_CAP = 0.001  # 거래 명목 ≤ 직전 20일 평균 거래대금의 0.1 % — 검수 R3(session_20261025_crypto_review §2-3)
ADV_DAYS = 20
MIN_US = 60 * 10**6
HALVES = [("2023-02-01", "2023-07-01"), ("2023-07-01", "2024-01-01"), ("2024-01-01", "2024-07-01"),
          ("2024-07-01", "2025-01-01"), ("2025-01-01", "2025-03-26")]


def sim_rows(rows, risk, margin_cap=1.0, policy="fit"):
    """combo_lab.sim_capped 동일 계산 + 행별 물량 배수 r['wmul'] (없으면 1, 0 도 정상값)."""
    ev = sorted([(r["t"], 1, i) for i, r in enumerate(rows) if r["sl"] in risk] +
                [(r["t_exit"], 0, i) for i, r in enumerate(rows) if r["sl"] in risk])
    eq = peak = 1.0; mdd = 0.0; opn = {}; mg = 0.0; pk = 0.0; cut = 0; n = 0
    for _, k, i in ev:
        r = rows[i]
        if k == 1:
            w = float(np.clip(1 + 2 * r["z"], 0, 10)) if r["sl"].startswith("A") else 1.0
            wm = r.get("wmul")
            if wm is not None:
                w *= float(wm)
            amt = eq * risk[r["sl"]] * w
            if amt <= 0:
                continue
            m = amt / r["stop_pct"] / CAP[r["sym"]]; free = margin_cap * eq - mg; n += 1
            if m > free:
                cut += 1
                if policy == "skip" or free <= 0:
                    continue
                amt *= free / m; m = free
            opn[i] = (amt, m); mg += m; pk = max(pk, mg / eq)
        elif i in opn:
            amt, m = opn.pop(i); mg -= m
            eq = max(1e-9, eq + amt * r["net"]); peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
    return eq, mdd, pk, cut / max(n, 1)


def frontier_rows(rows, rows26, risk, caps=(DD_CAP,), ks=KS):
    out = []
    for cap in caps:
        best = None
        for k in ks:
            e, m, pm, cs = sim_rows(rows, {a: b * k for a, b in risk.items()})
            if m <= cap and (best is None or e > best[0]):
                best = (e, k, m, pm, cs)
        if best:
            e2, m2, _, cs2 = sim_rows(rows26, {a: b * best[1] for a, b in risk.items()})
            out.append(dict(낙폭상한=cap, 배율=best[1], 수익=(best[0] - 1) * 100, 낙폭=best[2] * 100,
                            깎인비율=best[4] * 100, y2026=(e2 - 1) * 100, 낙폭2026=m2 * 100))
    return out


def base_rows():
    """기록(+16,328%)과 동일한 구성의 행 집합 (Terdien 채택안)."""
    import terdien_combo as TC
    za, zs = TC.zmap_a(), TC.zmap_sig("_cftc")
    return TC.build("", za, zs), TC.build("_2026", za, zs)


def apply_mult(rows, mult_fn):
    """각 행에 물량 배수 wmul 을 붙인다(배수 함수는 행 → 배수)."""
    return [dict(r, wmul=float(mult_fn(r))) for r in rows]


def half_year_table(rows_base, rows_smr, rows26_base, rows26_smr):
    """반기별 성과 — 각 반기 안에서만 복리(1.0 시작)."""
    out = []
    for name, (a, b) in zip([f"{x[0][:7]}~{x[1][:7]}" for x in HALVES], HALVES):
        ua, ub = US(a), US(b)
        sb = [r for r in rows_base if ua <= r["t"] < ub]
        ss = [r for r in rows_smr if ua <= r["t"] < ub]
        e1, m1, _, _ = sim_rows(sb, RISK_BASE)
        e2, m2, _, _ = sim_rows(ss, RISK_BASE)
        t26b = [r for r in rows26_base if ua <= r["t"] < ub]
        t26s = [r for r in rows26_smr if ua <= r["t"] < ub]
        e3, m3, _, _ = sim_rows(t26b, RISK_BASE)
        e4, m4, _, _ = sim_rows(t26s, RISK_BASE)
        out.append(dict(구간=name, 건수=len(sb), 기준수익=(e1 - 1) * 100, 기준낙폭=m1 * 100,
                        SMR수익=(e2 - 1) * 100, SMR낙폭=m2 * 100,
                        y2026기준=(e3 - 1) * 100, y2026SMR=(e4 - 1) * 100))
    return pl.DataFrame(out)


def block_bootstrap(rows_base, variants, n=BOOT_N, seed=SEED):
    """분기 블록 재표본 — 같은 블록 뽑기로 모든 구성을 짝지어 비교. variants: [(이름, rows, k)]
    j번째로 뽑힌 블록은 j번째 자리(q0 + j·91일)로 시각을 옮겨 이어 붙인다 — 원래 시각에 되돌려 넣으면 두 번 뽑힌 블록이
    같은 시각의 동시 포지션이 되어 증거금·복리가 겹친다(검수 S1-5)."""
    rng = np.random.default_rng(seed)
    idx = np.array([r["t"] for r in rows_base])
    q0 = US("2023-02-01")
    span = 91 * DAY
    blocks = []
    for k in range(8):
        a = q0 + k * span
        sel = np.nonzero((idx >= a) & (idx < a + span))[0]
        if len(sel):
            blocks.append((a, sel))
    res = {name: [] for name, _, _ in variants}
    for _ in range(n):
        pick = rng.integers(0, len(blocks), len(blocks))
        for name, rows, k in variants:
            path = []
            for j, p in enumerate(pick):
                a, sel = blocks[p]
                dt = q0 + j * span - a
                path += [dict(rows[i], t=rows[i]["t"] + dt, t_exit=rows[i]["t_exit"] + dt) for i in sel]
            e, _, _, _ = sim_rows(path, {a: b * k for a, b in RISK_BASE.items()})
            res[name].append((e - 1) * 100)
    out = {}
    base = np.array(res[variants[0][0]])
    for name, _, _ in variants:
        v = np.array(res[name])
        out[name] = dict(p10=float(np.percentile(v, 10)), p50=float(np.percentile(v, 50)),
                         p90=float(np.percentile(v, 90)),
                         차이p50=float(np.percentile(v - base, 50)),
                         기준보다좋을확률=float((v > base).mean()),
                         손실확률=float((v <= 0).mean()))
    return out


def load_mtm_bars(syms, start, end):
    """시가평가용 1분봉 {sym: {t, o, h, l}} — edge_scan.load_1m(홀드아웃 잠금 검사 포함)으로 읽는다."""
    keep = E.START, E.END
    E.START, E.END = start, end
    try:
        out = {}
        for s in syms:
            m = E.load_1m(s)
            out[s] = {k: m[k].to_numpy() for k in ("t", "o", "h", "l")}
        return out
    finally:
        E.START, E.END = keep


def load_adv(syms, start, end):
    """{sym: (일자 0시 us, 그 전 ADV_DAYS일 평균 거래대금 USDT)} — 그날 0시에 알 수 있는 값만 쓴다."""
    import duckdb
    lo = np.datetime64(start) - np.timedelta64(ADV_DAYS + 2, "D")
    out = {}
    for s in syms:
        E.assert_window_allowed(s, start, end, read_from=str(lo))
        q = f"""select epoch_us(date_trunc('day', open_time))::BIGINT d, sum({E.real_sql("quote_volume_e8")}) qv
                from (select open_time, quote_volume_e8 from read_parquet('{E.lake(s)}/{s}/bars_1m/year=202[1-6]/*/*.parquet')
                      where open_time >= TIMESTAMP '{lo}' and open_time < TIMESTAMP '{end}'
                      qualify row_number() over (partition by open_time order by revision desc) = 1)
                group by 1 order by 1"""
        r = duckdb.connect().execute(q).fetchnumpy()
        d, qv = r["d"].astype(np.int64), r["qv"].astype(float)
        c = np.concatenate([[0.0], np.cumsum(qv)])
        avg = np.full(len(d), np.nan)
        avg[ADV_DAYS:] = (c[ADV_DAYS:len(d)] - c[:len(d) - ADV_DAYS]) / ADV_DAYS  # d[j] 이전 ADV_DAYS일(d[j] 미포함)
        out[s] = (d, avg)
    return out


def adv_at(adv, sym, t):
    d, avg = adv[sym]
    j = int(np.searchsorted(d, t, side="right")) - 1
    return float(avg[j]) if j >= 0 and np.isfinite(avg[j]) else None


def _mtm_low(bars, legs, t0, t1):
    """[t0, t1) 동안 열린 다리들의 미실현 손익 합의 최솟값(1분 격자, 각 봉의 불리한 가격). 다리 = (sym, long, px, notional)."""
    if not legs or t1 <= t0:
        return 0.0
    grid = np.arange(t0 // MIN_US * MIN_US, t1, MIN_US)
    total = np.zeros(len(grid))
    for sym, long, px, notional in legs:
        b = bars[sym]
        i = np.clip(np.searchsorted(b["t"], grid, side="right") - 1, 0, len(b["t"]) - 1)
        worst = b["l"][i] if long else b["h"][i]
        total += notional * ((worst / px - 1) if long else (1 - worst / px))
    return float(total.min())


def _entry_amt(r, risk, eq, adv, liq_cap, e0):
    """sim_rows 물량(z·wmul) → 용량 상한 적용. (amt, 용량에 깎였나)"""
    w = float(np.clip(1 + 2 * r["z"], 0, 10)) if r["sl"].startswith("A") else 1.0
    if r.get("wmul") is not None:
        w *= float(r["wmul"])
    amt = eq * risk[r["sl"]] * w
    if amt <= 0 or adv is None or liq_cap is None:
        return amt, False
    a = adv_at(adv, r["sym"], r["t"])
    max_amt = liq_cap * a * r["stop_pct"] / e0 if a else 0.0
    return (max_amt, True) if amt > max_amt else (amt, False)


def sim_book(rows, risk, bars=None, adv=None, liq_cap=LIQ_CAP, e0=E0, one_per_sym=True, margin_cap=1.0):
    """sim_rows 물량 규칙 + 시가평가 낙폭(bars 가 있을 때) + 용량 상한(adv 가 있을 때) + 종목당 1포지션.
    미실현 손익은 수수료 전 가격 변화, 청산 시 확정 손익은 연구 행의 net R 그대로."""
    ev = sorted([(r["t"], 1, i) for i, r in enumerate(rows) if r["sl"] in risk] +
                [(r["t_exit"], 0, i) for i, r in enumerate(rows) if r["sl"] in risk])
    eq = peak = 1.0; mdd = mdd_mtm = 0.0; opn = {}; mg = 0.0; pk = 0.0
    n = cut = cap_cut = sym_skip = 0; last_t = ev[0][0] if ev else 0
    for t, k, i in ev:
        if bars is not None and opn:
            mdd_mtm = max(mdd_mtm, 1 - (eq + _mtm_low(bars, [o[2] for o in opn.values()], last_t, t)) / peak)
        last_t = t
        r = rows[i]
        if k == 1:
            if one_per_sym and any(rows[j]["sym"] == r["sym"] for j in opn):
                sym_skip += 1
                continue
            amt, capped = _entry_amt(r, risk, eq, adv, liq_cap, e0)
            n += 1; cap_cut += capped
            if amt <= 0:
                continue
            m = amt / r["stop_pct"] / CAP[r["sym"]]; free = margin_cap * eq - mg
            if m > free:
                cut += 1
                if free <= 0:
                    continue
                amt *= free / m; m = free
            leg = None
            if bars is not None:
                b = bars[r["sym"]]; j0 = min(int(np.searchsorted(b["t"], r["t"])), len(b["t"]) - 1)
                leg = (r["sym"], bool(r["long"]), float(b["o"][j0]), amt / r["stop_pct"])
            opn[i] = (amt, m, leg); mg += m; pk = max(pk, mg / eq)
        elif i in opn:
            amt, m, _ = opn.pop(i); mg -= m
            eq = max(1e-9, eq + amt * r["net"]); peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
            mdd_mtm = max(mdd_mtm, mdd)
    return dict(eq=eq, mdd=mdd, mdd_mtm=mdd_mtm if bars is not None else None, peak_margin=pk,
                cut=cut / max(n, 1), cap_cut=cap_cut / max(n, 1), sym_skip=sym_skip, n=n)


def frontier_book(rows, risk, bars, adv=None, cap=DD_CAP, ks=KS, **kw):
    """시가평가 낙폭 ≤ cap 안에서 최고 수익 배율 k. 2026 창은 넣지 않는다(배율 선택에 쓰지 않음 — 검수 R2·S1-6)."""
    best = None
    for k in ks:
        o = sim_book(rows, {a: b * k for a, b in risk.items()}, bars=bars, adv=adv, **kw)
        if o["mdd_mtm"] <= cap and (best is None or o["eq"] > best["eq"]):
            best = dict(o, k=float(k))
    return best


def k_curve(rows_base, rows_smr, rows26_base, rows26_smr):
    """k 스윕 곡선 — 개선이 낙폭 상한 근처의 k 선택 우연인지 확인."""
    out = []
    for k in KS:
        rb = {a: b * k for a, b in RISK_BASE.items()}
        eb, mb, _, _ = sim_rows(rows_base, rb)
        es, ms, _, _ = sim_rows(rows_smr, rb)
        e2b, _, _, _ = sim_rows(rows26_base, rb)
        e2s, _, _, _ = sim_rows(rows26_smr, rb)
        out.append(dict(k=k, 기준수익=(eb - 1) * 100, 기준낙폭=mb * 100, SMR수익=(es - 1) * 100,
                        SMR낙폭=ms * 100, y2026기준=(e2b - 1) * 100, y2026SMR=(e2s - 1) * 100))
    return pl.DataFrame(out)


def netting_check(rows_base, rows26_base, variants):
    """넛팅 규칙(종목당 1포지션) 재검증 — 기록 검증과 같은 규칙. variants: [(이름, rows, rows26)]"""
    import netting_lab as N
    P, P26 = N.prices(""), N.prices("_2026")
    out = []
    for mode in ("FLIP", "FLIP_STACK2", "FLIP_NOSTACK"):
        xb = N.net_positions(rows_base, P, mode); yb = N.net_positions(rows26_base, P26, mode)
        fb = frontier_rows(xb, yb, RISK_BASE)[0]
        row = dict(규칙=mode, 기준수익=fb["수익"], 기준_y2026=fb["y2026"])
        for name, rows, rows26 in variants:
            xs = N.net_positions(rows, P, mode); ys = N.net_positions(rows26, P26, mode)
            fs = frontier_rows(xs, ys, RISK_BASE)[0]
            row[f"{name}수익"] = fs["수익"]
            row[f"{name}_y2026"] = fs["y2026"]
        out.append(row)
    return pl.DataFrame(out)


def check_evaluator():
    """자체 평가기가 기준 평가기와 같은지 확인."""
    rows, rows26 = base_rows()
    for tag, rr in (("OOS", rows), ("2026", rows26)):
        a = sim_capped(rr, RISK_BASE)[:3]; b = sim_rows(rr, RISK_BASE)[:3]
        assert np.allclose(a, b), (tag, a, b)
    print("자체 평가기 == combo_lab.sim_capped 확인 완료")
    return rows, rows26


if __name__ == "__main__":
    check_evaluator()
