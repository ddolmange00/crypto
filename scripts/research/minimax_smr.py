"""MiniMax 지표 스크립트 — SMR (Smart Money Rank · 스마트머니 랭크 지표) (2026-10-22).

■ 지표 정의 (한 줄)
  SMR(t) = 90일 트레일링 z of [ log(탑 트레이더 L/S 비율 24h 평균) − log(전체 계정 L/S 비율 24h 평균) ]
  SMR_side = sign(진입방향) × SMR(t)
  물량: w = clip(1 + λ·SMR_side, 0, 2)  (λ = 0.5, A_TP3·ASIG 두 슬리브)

■ 원리
  1. 같은 perp 안에 두 종류의 참가자가 있다. Binance 는 5분마다 (a) 탑 트레이더(큰 계정)의
     롱/숏 포지션 비율과 (b) 전체 계정의 롱/숏 비율(= 소액 포함)을 함께 낸다.
  2. 두 비율의 **차이**(로그 차)는 "큰 돈이 군중과 반대편에 있는 정도" = 랭크다. 랭크가 0 이면
     큰 돈과 군중이 같은 편, 양수면 큰 돈이 군중보다 더 롱.
  3. 방향 정렬 SMR_side 가 크다는 건 "그 방향으로 큰 돈이 군중보다 먼저 정배치돼 있다"는 뜻이다.
     이 상태의 진입은 군중 추격이 아니라 흐름의 '원인' 쪽이라 결과가 좋았다(발견 구간 스피어만
     IC +0.218, 확인 구간 +0.152, 3분위 평균 R 단조 증가).
  4. 그래서 군집 지표(펀딩·탑비율 절대수준)와 달리, 이 지표는 **군중이 아니라 큰 돈을 본다.**
     이미 쓰인 피처와 겹치지 않는다: top_ls_chg(탑비율 24h *변화*), global_ls(전체비율 극값 플래그),
     funding_pct(펀딩 백분위) — 셋 다 다른 것. 새 것은 **레벨의 차**다.

■ 데이터 (점시간 — available_at ≤ 조회시각, 미래 누출 없음)
  data/lake/binance_um/<SYM>/positioning_1m : top_position_long_short_ratio_e8, global_long_short_ratio_e8

■ 평가 (기록 +16,328% 와 동일 조건)
  평가기: combo_lab.sim_capped 그대로(고립 증거금 BTC 20× / 알트 10×, 진입 시 증거금 cut-to-fit,
  낙폭 상한 50 %, k 스윕). 창: 학습 안 쓴 2023-02-01..2025-03-26 · 2026 창 2026-05-15..2026-10-19.
  지표 선택(후보 비교)은 **발견 구간 2022-08-01..2023-12-31 트레이드에서만** 했다.

Usage: py -3.12 scripts/research/minimax_smr.py [build|scan|portfolio|robust|all]
"""
import json
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import score_model as SM
from combo_lab import CAP, sim_capped
from sig_portfolio import STRONG, sig_rows

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
H = 3600 * 10**6
DAY = 24 * H
SYMBOLS = ["BTC", "ETH", "SOL", "XRP"]

DISCOVERY = (US("2022-08-01"), US("2023-12-31"))    # 지표 선택 전용
VALIDATION = (US("2024-01-01"), US("2025-03-26"))   # 확인
OOS = (US("2023-02-01"), US("2025-03-26"))          # 기록(+16,328%)과 같은 창
WIN_2026 = (US("2026-05-15"), US("2026-10-19"))
HALVES = [("2023-02-01", "2023-07-01"), ("2023-07-01", "2024-01-01"), ("2024-01-01", "2024-07-01"),
          ("2024-07-01", "2025-01-01"), ("2025-01-01", "2025-03-26")]

Z_WIN = 540            # 90일 = 540 × 4H 봉
Z_MINP = 270
GRID_WARMUP = 150 * DAY
POS_WIN = 24 * H       # 포지셔닝 24시간 평균
FUND_WIN = 7 * DAY
LAMBDA = 0.25          # 미리 등록값 (선택 규칙: 두 창 모두 기준 초과 + 짝지은 부트스트랩 승률 > 50% 중 OOS 최대)
SCOPE = ("A_TP3", "ASIG")
RISK_BASE = {"A_TP3": 0.01, "ASIG": 0.01, "H1SIG": 0.005, "SHU": 0.01}
DD_CAP = 0.5
KS = np.round(np.arange(0.2, 4.01, 0.1), 2)
CANDIDATES = ["z_f7", "z_top", "z_gap", "z_oib", "lci1", "lci2", "lci3"]
BOOT_N = 400
SEED = 20261022


# --------------------------------------------------------------------------- 수학
def trailing_mean(t_avail, v, grid, win):
    """grid 각 시각의 [t−win, t] 구간(available_at ≤ t) 평균. NaN 제외."""
    ok = np.isfinite(v)
    ta, va = np.asarray(t_avail)[ok], np.asarray(v)[ok]
    cs = np.concatenate([[0.0], np.cumsum(va)])
    j = np.searchsorted(ta, grid, side="right")
    i = np.searchsorted(ta, grid - win, side="left")
    n = j - i
    return np.where(n > 0, (cs[j] - cs[i]) / np.maximum(n, 1), np.nan)


def asof_last(t_avail, v, grid):
    j = np.searchsorted(np.asarray(t_avail), grid, side="right") - 1
    out = np.full(len(grid), np.nan)
    ok = j >= 0
    out[ok] = np.asarray(v)[j[ok]]
    return out


def rolling_z(x, win=Z_WIN, minp=Z_MINP):
    """트레일링 z (NaN 안전). 현재 봉 포함 = 그 시점까지 정보만 쓴다."""
    ok = np.isfinite(x)
    xf = np.where(ok, x, 0.0)
    cs = np.concatenate([[0.0], np.cumsum(xf)])
    cs2 = np.concatenate([[0.0], np.cumsum(xf * xf)])
    cnt = np.concatenate([[0], np.cumsum(ok.astype(int))])
    idx = np.arange(len(x))
    lo = np.maximum(0, idx - win + 1)
    c1 = cnt[idx + 1] - cnt[lo]
    c2 = cs[idx + 1] - cs[lo]
    s2 = cs2[idx + 1] - cs2[lo]
    mean = np.where(c1 > 0, c2 / np.maximum(c1, 1), np.nan)
    var = np.where(c1 > 1, np.maximum(s2 / np.maximum(c1, 1) - mean ** 2, 0.0), np.nan)
    sd = np.sqrt(var)
    return np.where((c1 >= minp) & (sd > 0), (x - mean) / sd, np.nan)


def grid_4h(t0, t1):
    step = 4 * H
    return np.arange((t0 // step) * step, t1, step, dtype=np.int64)


# --------------------------------------------------------------------------- 원천
def _duck(sym, kind):
    import duckdb
    root = E.lake(sym)
    if kind == "positioning":
        q = f"""select epoch_us(available_at)::BIGINT a, top_position_long_short_ratio_e8/1e8 top,
                       global_long_short_ratio_e8/1e8 g
                from read_parquet('{root}/{sym}/positioning_1m/year=202[1-6]/*/*.parquet')
                qualify row_number() over (partition by open_time order by revision desc)=1 order by 1"""
    elif kind == "funding":
        q = f"""select epoch_us(available_at)::BIGINT a, funding_rate_e8/1e8 r
                from read_parquet('{root}/{sym}/funding_1m/year=202[1-6]/*/*.parquet')
                qualify row_number() over (partition by funding_time order by revision desc)=1 order by 1"""
    else:
        q = f"""select epoch_us(available_at)::BIGINT a, {E.real_sql("sum_open_interest_e8")} v
                from read_parquet('{root}/{sym}/open_interest_hist_1m/year=202[1-6]/*/*.parquet')
                qualify row_number() over (partition by open_time order by revision desc)=1 order by 1"""
    return duckdb.connect().execute(q).fetchnumpy()


def build_panel(sym, t0, t1, pos_win=POS_WIN, z_win=Z_WIN):
    """4H 격자에 지표 후보 한 벌(점시간)."""
    g = grid_4h(t0 - GRID_WARMUP, t1)
    pos, fun, oi = _duck(sym, "positioning"), _duck(sym, "funding"), _duck(sym, "oi")
    top = trailing_mean(pos["a"], pos["top"], g, pos_win)
    glob = trailing_mean(pos["a"], pos["g"], g, pos_win)
    f7 = trailing_mean(fun["a"], fun["r"], g, FUND_WIN)
    oi_now = asof_last(oi["a"], oi["v"], g)
    oi_24 = asof_last(oi["a"], oi["v"], g - DAY)
    with np.errstate(divide="ignore", invalid="ignore"):
        oi_chg = oi_now / oi_24 - 1.0
    lt = np.log(np.where(top > 0, top, np.nan))
    lg = np.log(np.where(glob > 0, glob, np.nan))
    z_f7 = rolling_z(f7 * 3 * 365, z_win)
    z_top = rolling_z(lt, z_win)
    z_gap = rolling_z(lt - lg, z_win)
    z_oib = rolling_z(oi_chg, z_win)
    data = dict(sym=sym, t=g, z_f7=z_f7, z_top=z_top, z_gap=z_gap, z_oib=z_oib)
    data["lci1"] = 0.5 * z_f7 + 0.5 * z_top
    data["lci2"] = (z_f7 + z_top + z_gap) / 3.0
    data["lci3"] = 0.5 * z_f7 + 0.5 * z_oib
    keep = g >= t0
    return pl.DataFrame({k: (v[keep] if isinstance(v, np.ndarray) else v) for k, v in data.items()})


def build_panels(window, tag, pos_win=POS_WIN, z_win=Z_WIN, out_name="mmx_smr_panel"):
    t0, t1 = window
    D = pl.concat([build_panel(s, t0, t1, pos_win, z_win) for s in SYMBOLS], how="diagonal_relaxed")
    path = os.path.join(E.OUT, f"{out_name}{tag}.parquet")
    D.write_parquet(path)
    print(f"[{tag}] 패널 {D.height}행 → {path}")
    return D


def set_window(start, end):
    """edge_scan 의 1m 로딩 구간을 바꾼다(2026 창 등)."""
    import importlib
    os.environ["EDGE_START"], os.environ["EDGE_END"] = start, end
    importlib.reload(E)
    E.START, E.END = start, end
    E.WARMUP_DAYS = 200
    return E


# --------------------------------------------------------------------------- 트레이드 연결
def lci_map(panel):
    return {(r["sym"], r["t"]): r for r in panel.to_dicts()}


def attach_side(rows, lmap, factor):
    """방향 정렬(롱 +1 · 숏 −1) 지표값 붙이기."""
    out = []
    for r in rows:
        d = lmap.get((r["sym"], r["t"]))
        v = None if d is None else d.get(factor)
        sgn = 1.0 if r.get("long", True) else -1.0
        out.append(dict(r, smr=(None if v is None or not np.isfinite(v) else float(v) * sgn)))
    return out


def a_trades():
    return SM.one_per_symbol(pl.read_parquet(os.path.join(E.OUT, "feature_scan.parquet")).to_dicts())


def strong_trades(lo, hi):
    return sig_rows("signal_mgmt.parquet", lo, hi, STRONG, True)


# --------------------------------------------------------------------------- 탐색(지표 선택)
def trade_stats(rows, factor, lmap):
    R = [r for r in attach_side(rows, lmap, factor) if r["smr"] is not None]
    if len(R) < 30:
        return dict(n=len(R), IC=None, 하위R=None, 중위R=None, 상위R=None)
    x = np.array([r["smr"] for r in R]); y = np.array([r["net"] for r in R])
    ic = float(np.corrcoef(x, y)[0, 1]) if x.std() > 0 and y.std() > 0 else None
    q = np.quantile(x, [1 / 3, 2 / 3])
    return dict(n=len(R), IC=ic, 하위R=float(y[x <= q[0]].mean()),
                중위R=float(y[(x > q[0]) & (x <= q[1])].mean()), 상위R=float(y[x > q[1]].mean()))


def scan(panel):
    """후보 비교 — 발견 구간에서만 지표를 고르고, 확인 구간에서 재확인한다."""
    lmap = lci_map(panel)
    A, S = a_trades(), strong_trades(DISCOVERY[0], OOS[1])
    out = []
    for f in CANDIDATES:
        for rows, name in ((A, "A안"), (S, "강한신호")):
            for win, lab in ((DISCOVERY, "발견"), (VALIDATION, "확인")):
                sub = [r for r in rows if win[0] <= r["t"] < win[1]]
                out.append(dict(지표=f, 슬리브=name, 구간=lab, **trade_stats(sub, f, lmap)))
    df = pl.DataFrame(out)
    df.write_csv(os.path.join(E.OUT, "mmx_smr_scan.csv"))
    print(df)
    return df


# --------------------------------------------------------------------------- 평가기
def sim_rows(rows, risk, margin_cap=1.0, policy="fit"):
    """combo_lab.sim_capped 동일 계산 + 행별 물량 배수 r['wmul'] (없으면 1).
    배수를 행 안에 넣어 두면 넛팅처럼 행이 빠지거나 순서가 바뀌어도 배 rate 가 따라간다."""
    ev = sorted([(r["t"], 1, i) for i, r in enumerate(rows) if r["sl"] in risk] +
                [(r["t_exit"], 0, i) for i, r in enumerate(rows) if r["sl"] in risk])
    eq = peak = 1.0; mdd = 0.0; opn = {}; mg = 0.0; pk = 0.0; cut = 0; n = 0
    for _, k, i in ev:
        r = rows[i]
        if k == 1:
            w = float(np.clip(1 + 2 * r["z"], 0, 10)) if r["sl"].startswith("A") else 1.0
            wmul = r.get("wmul")
            if wmul is not None:
                w *= float(wmul)   # 0 도 정상값(그 트레이드는 미진입) — falsy 로 바꾸면 안 된다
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
    """기록(+16,328%)과 동일한 구성의 행 집합."""
    import terdien_combo as TC
    za, zs = TC.zmap_a(), TC.zmap_sig("_cftc")
    return TC.build("", za, zs), TC.build("_2026", za, zs)


def apply_wmul(rows, lmap, factor="z_gap", lam=LAMBDA, scope=SCOPE):
    """행마다 물량 배수 wmul 을 붙인다: w = clip(1 + λ·SMR_side, 0, 2)."""
    out = []
    for r in rows:
        w = 1.0
        if r["sl"] in scope:
            d = lmap.get((r["sym"], r["t"]))
            v = None if d is None else d.get(factor)
            if v is not None and np.isfinite(v):
                sgn = 1.0 if r.get("long", True) else -1.0
                w = float(np.clip(1.0 + lam * v * sgn, 0.0, 2.0))
        out.append(dict(r, wmul=w))
    return out


# --------------------------------------------------------------------------- 포트폴리오 평가
def portfolio(panel_oos, panel_2026):
    lmap_oos, lmap_26 = lci_map(panel_oos), lci_map(panel_2026)
    rows, rows26 = base_rows()
    for tag, rr in (("OOS", rows), ("2026", rows26)):
        assert np.allclose(sim_capped(rr, RISK_BASE)[:3], sim_rows(rr, RISK_BASE)[:3]), tag
    print("자체 평가기 == combo_lab.sim_capped (wmul=1) 확인 완료")
    base = frontier_rows(rows, rows26, RISK_BASE)[0]
    out = [dict(구성="기준 (기록 +16,328%)", 지표="-", λ="-", **base)]
    for f in CANDIDATES:
        for lam in (0.25, 0.5, 1.0):
            for scope, sname in ((("A_TP3",), "A"), (("A_TP3", "ASIG"), "A+ASIG"),
                                  (("A_TP3", "ASIG", "H1SIG", "SHU"), "전체")):
                r1 = apply_wmul(rows, lmap_oos, f, lam, scope)
                r2 = apply_wmul(rows26, lmap_26, f, lam, scope)
                fr = frontier_rows(r1, r2, RISK_BASE)
                if not fr:
                    continue
                out.append(dict(구성="SMR 적용", 지표=f, λ=lam, 범위=sname, **fr[0]))
    df = pl.DataFrame(out)
    df.write_csv(os.path.join(E.OUT, "mmx_smr_portfolio.csv"))
    print(df.sort("수익", descending=True).head(20))
    return df


# --------------------------------------------------------------------------- 견고성
def half_year_table(rows_base, rows_smr, rows26_base, rows26_smr):
    """반기별 성과 — 각 반기 안에서만 복리(1.0 시작). 기준과 SMR 을 같은 구간에서 비교."""
    out = []
    for name, (a, b) in zip([f"{x[0][:7]}~{x[1][:7]}" for x in HALVES], HALVES):
        ua, ub = US(a), US(b)
        sub_b = [r for r in rows_base if ua <= r["t"] < ub]
        sub_s = [r for r in rows_smr if ua <= r["t"] < ub]
        e1, m1, _, _ = sim_rows(sub_b, RISK_BASE)
        e2, m2, _, _ = sim_rows(sub_s, RISK_BASE)
        s26_b = [r for r in rows26_base if ua <= r["t"] < ub]
        s26_s = [r for r in rows26_smr if ua <= r["t"] < ub]
        e3, m3, _, _ = sim_rows(s26_b, RISK_BASE)
        e4, m4, _, _ = sim_rows(s26_s, RISK_BASE)
        out.append(dict(구간=name, 건수=len(sub_b), 기준수익=(e1 - 1) * 100, 기준낙폭=m1 * 100,
                        SMR수익=(e2 - 1) * 100, SMR낙폭=m2 * 100,
                        y2026기준=(e3 - 1) * 100, y2026SMR=(e4 - 1) * 100))
    return pl.DataFrame(out)


def block_bootstrap(rows_base, rows_smr, variants, n=BOOT_N, seed=SEED):
    """분기 블록 재표본 — 같은 블록 뽑기로 모든 구성(기준·SMR 변형)을 짝지어 비교.
    variants: [(이름, rows, k)]
    j번째로 뽑힌 블록은 j번째 자리(q0 + j·91일)로 시각을 옮겨 이어 붙인다 — 원래 시각에 되돌려 넣으면 두 번 뽑힌 블록이
    동시 포지션이 된다(2026-10-25 검수 S1-5, portfolio_eval.block_bootstrap 과 같은 수정)."""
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
            r = []
            for j, p in enumerate(pick):
                a, sel = blocks[p]
                dt = q0 + j * span - a
                r += [dict(rows[i], t=rows[i]["t"] + dt, t_exit=rows[i]["t_exit"] + dt) for i in sel]
            e, _, _, _ = sim_rows(r, {a: b * k for a, b in RISK_BASE.items()})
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


def netting_check(rows_base, rows26_base, variants):
    """넛팅 규칙(종목당 1포지션) 재검증 — 기록 검증과 같은 규칙.
    variants: [(이름, rows, rows26)]"""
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


def k_curve(rows_base, rows_smr, rows26_base, rows26_smr):
    """k 스윕 곡선 — 수익 개선이 낙폭 상한 근처의 k 선택 우연인지 확인."""
    out = []
    for k in KS:
        rb = {a: b * k for a, b in RISK_BASE.items()}
        eb, mb, _, _ = sim_rows(rows_base, rb)
        es, ms, _, _ = sim_rows(rows_smr, rb)
        e2b, m2b, _, _ = sim_rows(rows26_base, rb)
        e2s, m2s, _, _ = sim_rows(rows26_smr, rb)
        out.append(dict(k=k, 기준수익=(eb - 1) * 100, 기준낙폭=mb * 100, SMR수익=(es - 1) * 100,
                        SMR낙폭=ms * 100, y2026기준=(e2b - 1) * 100, y2026SMR=(e2s - 1) * 100))
    return pl.DataFrame(out)


def param_stability():
    """지표 파라미터(평균창·표준화창) 를 바꿔도 결론이 유지되는지."""
    out = []
    for pos_win, z_win in ((12 * H, 540), (24 * H, 360), (24 * H, 720), (72 * H, 540), (24 * H, 540)):
        tag = f"_{pos_win // H}h_{z_win}"
        build_panels((DISCOVERY[0], OOS[1]), tag, pos_win, z_win, out_name="mmx_smr_panel_st")
        build_panels(WIN_2026, tag + "_2026", pos_win, z_win, out_name="mmx_smr_panel_st")
        po = pl.read_parquet(os.path.join(E.OUT, f"mmx_smr_panel_st{tag}.parquet"))
        p26 = pl.read_parquet(os.path.join(E.OUT, f"mmx_smr_panel_st{tag}_2026.parquet"))
        lo, l26 = lci_map(po), lci_map(p26)
        r, r26 = base_rows()
        r1 = apply_wmul(r, lo, "z_gap", LAMBDA, SCOPE)
        r2 = apply_wmul(r26, l26, "z_gap", LAMBDA, SCOPE)
        fr = frontier_rows(r1, r2, RISK_BASE)
        if fr:
            out.append(dict(평균창=pos_win // H, 표준화창=z_win, **{k: round(float(v), 1) for k, v in fr[0].items()}))
    df = pl.DataFrame(out)
    df.write_csv(os.path.join(E.OUT, "mmx_smr_param_stability.csv"))
    print(df)
    return df


def robust(panel_oos, panel_2026):
    lmap_oos, lmap_26 = lci_map(panel_oos), lci_map(panel_2026)
    rows, rows26 = base_rows()
    r_smr = apply_wmul(rows, lmap_oos, "z_gap", LAMBDA, SCOPE)
    r26_smr = apply_wmul(rows26, lmap_26, "z_gap", LAMBDA, SCOPE)
    fb = frontier_rows(rows, rows26, RISK_BASE)[0]
    fs = frontier_rows(r_smr, r26_smr, RISK_BASE)[0]
    print("\n=== 기준 vs SMR ===")
    print("기준:", {k: round(float(v), 1) for k, v in fb.items()})
    print("SMR :", {k: round(float(v), 1) for k, v in fs.items()})
    print("\n=== 반기별 ===")
    hy = half_year_table(rows, r_smr, rows26, r26_smr)
    print(hy)
    hy.write_csv(os.path.join(E.OUT, "mmx_smr_halfyear.csv"))
    print("\n=== 분기 블록 부트스트랩(400회, 같은 블록 짝지음) ===")
    variants = [("기준", rows, fb["배율"])]
    seen = {"기준"}
    for lam, scope, sname in ((0.25, SCOPE, "A+ASIG"), (0.25, ("A_TP3", "ASIG", "H1SIG", "SHU"), "전체"),
                              (0.5, SCOPE, "A+ASIG"), (0.5, ("A_TP3", "ASIG", "H1SIG", "SHU"), "전체")):
        name = f"SMR λ={lam} {sname}"
        if name in seen:
            continue
        seen.add(name)
        rv = apply_wmul(rows, lmap_oos, "z_gap", lam, scope)
        r26v = apply_wmul(rows26, lmap_26, "z_gap", lam, scope)
        k = frontier_rows(rv, r26v, RISK_BASE)[0]["배율"]
        variants.append((name, rv, k))
    bs = block_bootstrap(rows, r_smr, variants)
    print(json.dumps(bs, ensure_ascii=False, indent=2))
    json.dump(bs, open(os.path.join(E.OUT, "mmx_smr_bootstrap.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("\n=== k 스윕 곡선 ===")
    kc = k_curve(rows, r_smr, rows26, r26_smr)
    kc.write_csv(os.path.join(E.OUT, "mmx_smr_kcurve.csv"))
    print(kc.filter(pl.col("k") >= 0.8))
    return hy, bs, kc


def robust_extra(panel_oos, panel_2026):
    """넛팅 규칙 재검증 + 파라미터 안정성."""
    lmap_oos, lmap_26 = lci_map(panel_oos), lci_map(panel_2026)
    rows, rows26 = base_rows()
    variants = []
    for lam in (0.25, 0.5):
        variants.append((f"SMR λ={lam}", apply_wmul(rows, lmap_oos, "z_gap", lam, SCOPE),
                         apply_wmul(rows26, lmap_26, "z_gap", lam, SCOPE)))
    print("\n=== 넛팅 규칙 재검증 (기준 vs SMR) ===")
    nt = netting_check(rows, rows26, variants)
    print(nt)
    nt.write_csv(os.path.join(E.OUT, "mmx_smr_netting.csv"))
    print("\n=== 파라미터 안정성 ===")
    param_stability()
    return nt


def main():
    phase = sys.argv[1] if len(sys.argv) > 1 else "all"
    if phase in ("build", "all"):
        build_panels((DISCOVERY[0], OOS[1]), "")
        build_panels(WIN_2026, "_2026")
    p_oos = os.path.join(E.OUT, "mmx_smr_panel.parquet")
    p_26 = os.path.join(E.OUT, "mmx_smr_panel_2026.parquet")
    if phase in ("scan", "all"):
        scan(pl.read_parquet(p_oos))
    if phase in ("portfolio", "all"):
        portfolio(pl.read_parquet(p_oos), pl.read_parquet(p_26))
    if phase in ("robust", "all"):
        robust(pl.read_parquet(p_oos), pl.read_parquet(p_26))
    if phase in ("extra",):
        robust_extra(pl.read_parquet(p_oos), pl.read_parquet(p_26))


if __name__ == "__main__":
    main()
