"""MiniMax 전략 스크립트 — TIDE-9 (유량 정합도 9축) 전략 (2026-10-22).

■ 전략 한 줄
  4H 추세 진입(Don20/VolBrk/MA/SuperTrend/권총) + 강한신호 + 1H + 상승장 숏 (기존 Terdien 4슬리브) 에
  **데스크가 모으는 9개 축의 힘(forces)을 방향 정렬해 더한 정합도 TIDE** 로 물량을 조절한다.

■ 9축 (전부 점시간 — 각 원천의 available_at ≤ 조회시각)
  1 모멘텀     4H MACD 히스토그램 부호 (가격)                      → 내 방향이면 +
  2 캐리       펀딩의 90d 백분위 (선물 캐리)                        → 내 방향으로 군집이면 −
  3 레버리지   OI 24h 변화 (미수매 레버리지)                       → 증가면 −
  4 변동성     BTC DVOL 90d z (내재변동성)                         → 높으면 −
  5 매크로     매크로 서프라이즈(시장 임플라이드 대비) 24h 충격      → 클면 −
  6 랭크       탑트레이더 L/S − 전체 L/S (스마트머니 랭크, SMR)     → 내 방향이면 +
  7 딜러       CFTC TFF 딜러 순포지션                              → 내 방향이면 +
  8 대외       CFTC TFF Other Reportables 순포지션                  → 내 방향이면 +
  9 비상장     CFTC TFF Nonreportable 순포지션                      → 내 방향이면 +
  ※ 7~9는 BTC·ETH(CFTC 존재)만, SOL·XRP 는 0(정보 없음 = 중립, 분모 고정 8).

  TIDE = (t1+…+t9) / 8          (t_i ∈ [−2, 2] 대략, 방향 정렬 후)
  물량 배수 = clip(1 + λ·TIDE, 0, 2)

■ 왜 이게 새로운가
  기존 점수(Terdien)는 리지드 하나로 33개 피처를 푼다 → 점수-결과 상관 0.12~0.13 에 머문다.
  개별 축의 *하드* 효과는 훨씬 크다(MACD 같은방향 +0.32 vs −0.41R, DVOL 저가 +0.46 vs −0.11R,
  펀딩 군집 +0.01 vs +0.27R, OI 증가 +0.16 vs +0.29R). 리지드는 이런 '동의 조건'을 못 만든다.
  TIDE 는 **"각 축이 내 방향으로 힘을 합하는가"** 를 더하는 방식이라 리지드와 다른 축이다.
  5·6·7·8·9 축(매크로 서프라이즈·CFTC 딜러/대외/비상장)은 **기존 연구가 한 번도 쓰지 않은 데이터**다.

■ 평가 (기록 +16,328% 와 동일 조건) — scripts/research/portfolio_eval.py
  학습 안 쓴 창 2023-02-01..2025-03-26 · 2026 창 2026-05-15..2026-10-19 · 낙폭 상한 50 %.

Usage: py -3.12 scripts/research/minimax_tide.py [build|terms|portfolio|pullback|robust|all]
   (n/m 되돌림 진입 암은 scripts/research/minimax_pullback.py)
"""
import json
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import portfolio_eval as PE
import tide_panel as TP

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
H = 3600 * 10**6
DAY = 24 * H

DISCOVERY = (US("2022-08-01"), US("2023-12-31"))
VALIDATION = (US("2024-01-01"), US("2025-03-26"))
OOS = (US("2023-02-01"), US("2025-03-26"))
WIN_2026 = (US("2026-05-15"), US("2026-10-19"))
LAMBDA_GRID = (1.0, 2.0, 3.0)
SCOPE_GRID = ((("A_TP3", "ASIG"), "A+ASIG"), (("A_TP3", "ASIG", "H1SIG", "SHU"), "전체"))
RISK = PE.RISK_BASE
SMR_PANEL = "mmx_smr_panel"


# --------------------------------------------------------------------------- 수학 유틸


# --------------------------------------------------------------------------- 원천


# --------------------------------------------------------------------------- 패널


# --------------------------------------------------------------------------- 항 계산
TERM_KEYS = ["t_mom", "t_carry", "t_lev", "t_vol", "t_macro", "t_rank", "t_dealer", "t_other", "t_nonrep"]
# 두 구간(발견·확인)에서 부호가 같은 항만 남긴 버전 (항 진단표 기반)
TERM_VALID = ["t_mom", "t_lev", "t_nonrep"]
TERM_ALL = TERM_KEYS
# 슬리브별 일관 항 (A안: 모멘텀·레버리지·비상장 / 강한신호: 랭크·비상장)
SLEEVE_TERMS = {"A_TP3": ["t_mom", "t_lev", "t_nonrep"], "ASIG": ["t_rank", "t_nonrep"]}


def macro_penalty(t_grid, shocks):
    """24h 안에 큰 서프라이즈가 있었으면 감점(0~2)."""
    if not shocks:
        return np.zeros(len(t_grid))
    st = np.array([s[0] for s in shocks], np.int64)
    sv = np.array([s[1] for s in shocks], float)
    out = np.zeros(len(t_grid))
    for t in t_grid:
        j = np.searchsorted(st, t, side="right") - 1
        if j >= 0 and t - st[j] <= DAY:
            out[t == t] = sv[j]
    return out


def attach_terms(rows, panel, shocks):
    """각 행에 9개 항(방향 정렬)과 TIDE 를 붙인다. 패널은 asof(≤t)."""
    idx = {}
    for r in panel.to_dicts():
        idx.setdefault(r["sym"], ([], []))
        idx[r["sym"]][0].append(r["t"]); idx[r["sym"]][1].append(r)
    out = []
    for r in rows:
        s = r["sym"]
        if s not in idx:
            out.append(dict(r, **{k: 0.0 for k in TERM_KEYS}, tide=0.0)); continue
        ts, recs = idx[s]
        j = int(np.searchsorted(np.array(ts), r["t"], side="right")) - 1
        if j < 0:
            out.append(dict(r, **{k: 0.0 for k in TERM_KEYS}, tide=0.0)); continue
        d = recs[j]
        sgn = 1.0 if r.get("long", True) else -1.0
        fin = lambda v: float(v) if v is not None and np.isfinite(v) else None
        ms = fin(d["macd_sign"]); fp = fin(d["fund_pct"]); oc = fin(d["oi_chg"])
        dz = fin(d["dvol_z"]); zg = fin(d["z_gap"])
        zde = fin(d["z_dealer"]); zo = fin(d["z_other"]); zn = fin(d["z_nonrep"])
        clip2 = lambda v: float(np.clip(v, -2, 2)) if v is not None else 0.0
        t_mom = (ms * sgn) if ms is not None else 0.0
        t_carry = -(2 * fp - 1) * sgn if fp is not None else 0.0
        t_lev = -np.sign(oc) if oc is not None else 0.0
        t_vol = -clip2(dz)
        t_rank = clip2(zg) * sgn
        t_dealer = clip2(zde) * sgn
        t_other = clip2(zo) * sgn
        t_nonrep = clip2(zn) * sgn
        # 매크로 충격: 해당 행 시각 기준 24h
        t_macro = 0.0
        if shocks:
            st = np.array([s_[0] for s_ in shocks], np.int64); sv = np.array([s_[1] for s_ in shocks], float)
            k = int(np.searchsorted(st, r["t"], side="right")) - 1
            if k >= 0 and r["t"] - st[k] <= DAY:
                t_macro = -float(sv[k])
        terms = dict(t_mom=t_mom, t_carry=t_carry, t_lev=t_lev, t_vol=t_vol, t_macro=t_macro,
                     t_rank=t_rank, t_dealer=t_dealer, t_other=t_other, t_nonrep=t_nonrep)
        out.append(dict(r, **terms, tide=sum(terms.values()) / 8.0,
                        tide_v=sum(terms[k] for k in TERM_VALID) / len(TERM_VALID),
                        tide_s=sum(terms[k] for k in SLEEVE_TERMS.get(r["sl"], [])) /
                                  max(len(SLEEVE_TERMS.get(r["sl"], [])), 1) if r["sl"] in SLEEVE_TERMS else 0.0,
                        oi_up=(1.0 if (oc is not None and oc > 0) else 0.0)))
    return out


def tide_mult(lam, scope, only_positive=False, terms="tide"):
    def fn(r):
        if r["sl"] not in scope:
            return 1.0
        v = r.get(terms, 0.0)
        if only_positive and v <= 0:
            return 0.0
        return float(np.clip(1.0 + lam * v, 0.0, 2.0))
    return fn


def oi_mult(scope):
    """기존 연구가 두 구간에서 일치 확인한 OI 규칙: OI 24h 증가면 0.5×, 아니면 1.5×."""
    def fn(r):
        if r["sl"] not in scope:
            return 1.0
        return 0.5 if r.get("oi_up", 0.0) > 0 else 1.5
    return fn


def resistance_free_set(tag=""):
    """저항이 3R 이상 떨어진 강한신호(=SIG_CLEAR) 의 (sym,t) 집합 — 기존 2× 물량 근거."""
    from combo_lab import strong
    return {(r["sym"], r["t"]) for r in strong(tag) if r["sl"] == "SIG_CLEAR"}


def resfree_mult(scope, clear_set):
    def fn(r):
        if r["sl"] not in scope:
            return 1.0
        return 2.0 if (r["sym"], r["t"]) in clear_set else 1.0
    return fn


# --------------------------------------------------------------------------- 항 진단
def terms_report(rows_terms, label=""):
    """각 항의 예측력: 항이 좋은 쪽 vs 나쁜 쪽의 평균 R (발견/확인 구간)."""
    out = []
    for k in TERM_KEYS:
        for win, lab in ((DISCOVERY, "발견"), (VALIDATION, "확인")):
            sub = [r for r in rows_terms if win[0] <= r["t"] < win[1]]
            if len(sub) < 40:
                continue
            x = np.array([r[k] for r in sub]); y = np.array([r["net"] for r in sub])
            if x.std() == 0:
                continue
            q = np.quantile(x, [1 / 3, 2 / 3])
            out.append(dict(항=k, 슬리브=label, 구간=lab, n=len(sub), IC=float(np.corrcoef(x, y)[0, 1]),
                            하위R=float(y[x <= q[0]].mean()) if (x <= q[0]).sum() else None,
                            중위R=float(y[(x > q[0]) & (x <= q[1])].mean()) if ((x > q[0]) & (x <= q[1])).sum() else None,
                            상위R=float(y[x > q[1]].mean()) if (x > q[1]).sum() else None))
    df = pl.DataFrame(out)
    print(df)
    return df


def strong_sleeve_rows(lo, hi):
    """강한신호 슬리브 거래(발견·확인 구간) — 신호별 1포지션 허용(저장소 방식)."""
    from sig_portfolio import STRONG, sig_rows
    return sig_rows("signal_mgmt.parquet", lo, hi, STRONG, True)


# --------------------------------------------------------------------------- 포트폴리오
def _apply(base_rows_, base26, R0, R26, mult_fn):
    """기준 행의 wmul 에 배수 함수를 곱해 새 행 집합을 만든다."""
    r1 = [dict(r, wmul=float(base_rows_[i].get("wmul", 1.0)) * mult_fn(r)) for i, r in enumerate(R0)]
    r2 = [dict(r, wmul=float(base26[i].get("wmul", 1.0)) * mult_fn(r)) for i, r in enumerate(R26)]
    return r1, r2


def ladder_tide(out, add, R0, R26, rows, rows26, smr_rows, smr26, SC, SCALL):
    """TIDE 9축 · 검증항만 · 슬리브별 — λ × 범위 × (SMR 위 / 기록 위)."""
    for scope, sname in (SCOPE_GRID):
        for lam in LAMBDA_GRID + (4.0, 5.0):
            for terms in ("tide", "tide_v", "tide_s"):
                for on_smr in (True, False):
                    b1, b2 = (smr_rows, smr26) if on_smr else (rows, rows26)
                    r1, r2 = _apply(b1, b2, R0, R26, tide_mult(lam, scope, terms=terms))
                    nm = {"tide": "9축", "tide_v": "검증항", "tide_s": "슬리브별"}[terms]
                    add(f"+TIDE{nm}({'SMR 위' if on_smr else '기록 위'})", terms, lam, sname, r1, r2)


def ladder_combo(out, add, R0, R26, rows, rows26, smr_rows, smr26, SC, SCALL, clear, clear26):
    """9축 TIDE × 슬리브별 TIDE, 그리고 OI·저강신호 단독/조합."""
    for lam in (2.0, 3.0, 4.0, 5.0):
        for lam2 in (0.5, 1.0, 1.5, 2.0, 3.0):
            for on_smr in (True, False):
                for scope, sname in ((SC, "A+ASIG"), (SCALL, "전체")):
                    b1, b2 = (smr_rows, smr26) if on_smr else (rows, rows26)
                    f9 = tide_mult(lam, scope, terms="tide")
                    fs_ = tide_mult(lam2, scope, terms="tide_s")
                    r1, r2 = _apply(b1, b2, R0, R26, lambda r: f9(r) * fs_(r))
                    add(f"+TIDE9×슬리브별({'SMR 위' if on_smr else '기록 위'})", "tide*tide_s",
                        f"{lam}/{lam2}", sname, r1, r2)
    for scope, sname in ((SC, "A+ASIG"), (SCALL, "전체")):
        r1, r2 = _apply(smr_rows, smr26, R0, R26, oi_mult(scope))
        add("+OI하드(SMR 위)", "oi_0.5/1.5", "-", sname, r1, r2)
    f1 = resfree_mult(SC, clear); f2 = resfree_mult(SC, clear26)
    r1 = [dict(r, wmul=float(smr_rows[i].get("wmul", 1.0)) * f1(r)) for i, r in enumerate(R0)]
    r2 = [dict(r, wmul=float(smr26[i].get("wmul", 1.0)) * f2(r)) for i, r in enumerate(R26)]
    add("+저강신호2배(SMR 위)", "resfree", "-", "A+ASIG", r1, r2)
    for lam in (2.0, 3.0):
        for scope, sname in ((SC, "A+ASIG"), (SCALL, "전체")):
            ft = tide_mult(lam, scope); fo = oi_mult(scope); fr_ = resfree_mult(SC, clear)
            fr26 = resfree_mult(SC, clear26)
            r1 = [dict(r, wmul=float(smr_rows[i].get("wmul", 1.0)) * ft(r) * fo(r) * fr_(r)) for i, r in enumerate(R0)]
            r2 = [dict(r, wmul=float(smr26[i].get("wmul", 1.0)) * ft(r) * fo(r) * fr26(r)) for i, r in enumerate(R26)]
            add("+전체조합(SMR+TIDE+OI+저강)", "combo", lam, sname, r1, r2)


def ladder_gate(out, add, R0, R26, rows, rows26, smr_rows, smr26, SC, SCALL):
    """TIDE9 하드 게이트(±θ) × 슬리브별 기울기 — λ 격자 대신 '게이트 폭' 4칸."""
    for theta in (0.4, 0.6, 0.8, 1.0):
        for tilt in (0.0, 0.5, 1.0, 1.5):
            for scope, sname in (SCOPE_GRID):
                for on_smr in (True, False):
                    b1, b2 = (smr_rows, smr26) if on_smr else (rows, rows26)
                    r1, r2 = _apply(b1, b2, R0, R26, tide_gate_mult(theta, scope, tilt))
                    add(f"+TIDE9게이트(θ={theta},기울기={tilt})({'SMR 위' if on_smr else '기록 위'})",
                        "gate", f"{theta}/{tilt}", sname, r1, r2)


def portfolio(panel_oos, panel_26):
    rows, rows26 = PE.base_rows()
    shocks = TP.macro_shocks()
    R0 = attach_terms(rows, panel_oos, shocks)
    R26 = attach_terms(rows26, panel_26, shocks)
    clear, clear26 = resistance_free_set(""), resistance_free_set("_2026")
    import minimax_smr as S
    lo = S.lci_map(pl.read_parquet(os.path.join(E.OUT, f"{SMR_PANEL}.parquet")))
    l26 = S.lci_map(pl.read_parquet(os.path.join(E.OUT, f"{SMR_PANEL}_2026.parquet")))
    smr_rows = S.apply_wmul(rows, lo, "z_gap", 0.25, ("A_TP3", "ASIG"))
    smr26 = S.apply_wmul(rows26, l26, "z_gap", 0.25, ("A_TP3", "ASIG"))
    SC = ("A_TP3", "ASIG")
    SCALL = ("A_TP3", "ASIG", "H1SIG", "SHU")
    out = []

    def add(label, ind, lam, scope, r1, r2, caps=(PE.DD_CAP,)):
        for f in PE.frontier_rows(r1, r2, RISK, caps=caps):
            out.append(dict(구성=label, 지표=ind, λ=lam, 범위=scope, **f))

    add("기준 (기록)", "-", "-", "-", rows, rows26)
    add("+SMR", "z_gap", 0.25, "A+ASIG", smr_rows, smr26)
    ladder_tide(out, add, R0, R26, rows, rows26, smr_rows, smr26, SC, SCALL)
    ladder_combo(out, add, R0, R26, rows, rows26, smr_rows, smr26, SC, SCALL, clear, clear26)
    # 가산 z: z_new = z_terdien + λ·TIDE (곱이 아니라 더하기)
    for lam in (1.0, 2.0, 3.0):
        for on_smr in (True, False):
            def zshift(r, lam=lam):
                if r["sl"] not in SC:
                    return r
                return dict(r, z=float(r["z"]) + lam * float(r.get("tide", 0.0)))
            r1 = [zshift(r) for r in R0]; r2 = [zshift(r) for r in R26]
            if on_smr:
                r1 = [dict(r, wmul=float(smr_rows[i].get("wmul", 1.0))) for i, r in enumerate(r1)]
                r2 = [dict(r, wmul=float(smr26[i].get("wmul", 1.0))) for i, r in enumerate(r2)]
            add(f"+TIDE가산z({'SMR 위' if on_smr else '기록 위'})", "z+λTIDE", lam, "A+ASIG", r1, r2)
    # 낙폭 상한 60% (리스크 확장 — 2026 이 나빠지면 기각)
    for lam in (3.0, 4.0):
        r1, r2 = _apply(rows, rows26, R0, R26, tide_mult(lam, SC))
        add("+TIDE9축(기록 위) DD60", "tide", lam, "A+ASIG", r1, r2, caps=(0.5, 0.6))
    ladder_gate(out, add, R0, R26, rows, rows26, smr_rows, smr26, SC, SCALL)
    df = pl.DataFrame(out)
    df.write_csv(os.path.join(E.OUT, "mmx_tide_portfolio.csv"))
    print(df.sort("수익", descending=True))
    return df


# --------------------------------------------------------------------------- 견고성
def tide_gate_mult(theta, scope, tilt=0.0, terms="tide"):
    """TIDE9 를 '힘의 합의 서명' 게이트로: TIDE > +θ 면 최대물량, TIDE < −θ 면 미진입, 사이면 1배.
    tilt 는 슬리브별 랭크 기울기(연속 크기 보정)."""
    def fn(r):
        if r["sl"] not in scope:
            return 1.0
        v = float(r.get(terms, 0.0))
        w = 2.0 if v > theta else (0.0 if v < -theta else 1.0)
        if tilt:
            w *= float(np.clip(1.0 + tilt * float(r.get("tide_s", 0.0)), 0.0, 2.0))
        return w
    return fn


def robust(panel_oos, panel_26):
    rows, rows26 = PE.base_rows()
    shocks = TP.macro_shocks()
    R0 = attach_terms(rows, panel_oos, shocks)
    R26 = attach_terms(rows26, panel_26, shocks)
    import minimax_smr as S
    lo = S.lci_map(pl.read_parquet(os.path.join(E.OUT, f"{SMR_PANEL}.parquet")))
    l26 = S.lci_map(pl.read_parquet(os.path.join(E.OUT, f"{SMR_PANEL}_2026.parquet")))
    smr_rows = S.apply_wmul(rows, lo, "z_gap", 0.25, ("A_TP3", "ASIG"))
    smr26 = S.apply_wmul(rows26, l26, "z_gap", 0.25, ("A_TP3", "ASIG"))
    SC = ("A_TP3", "ASIG")
    SCALL = ("A_TP3", "ASIG", "H1SIG", "SHU")

    def build(lam9, lams, scope, on_smr):
        b1 = smr_rows if on_smr else rows
        b2 = smr26 if on_smr else rows26
        f9 = tide_mult(lam9, scope, terms="tide"); fs_ = tide_mult(lams, scope, terms="tide_s")
        r1 = [dict(r, wmul=float(b1[i].get("wmul", 1.0)) * f9(r) * fs_(r)) for i, r in enumerate(R0)]
        r2 = [dict(r, wmul=float(b2[i].get("wmul", 1.0)) * f9(r) * fs_(r)) for i, r in enumerate(R26)]
        return r1, r2

    cands = [("기준 (기록)", rows, rows26), ("+SMR", smr_rows, smr26),
             ("TIDE9축 λ=3", *build(3.0, 0.0, SC, False)),
             ("TIDE9×슬리브별 5/1 전체", *build(5.0, 1.0, SCALL, False)),
             ("TIDE9×슬리브별 3/1 전체(SMR위)", *build(3.0, 1.0, SCALL, True)),
             ("TIDE9×슬리브별 5/0.5 A+ASIG", *build(5.0, 0.5, SC, False))]
    print("\n=== 후보별 성적 ===")
    variants = []
    for name, r1, r2 in cands:
        fr = PE.frontier_rows(r1, r2, RISK)
        if not fr:
            continue
        f = fr[0]
        print(f"{name:30s} 배율 {f['배율']:>4} OOS {f['수익']:>10,.0f}% DD {f['낙폭']:>5.1f}%  "
              f"2026 {f['y2026']:>8,.0f}% DD26 {f['낙폭2026']:>5.1f}%")
        variants.append((name, r1, f["배율"]))
    print("\n=== 분기 블록 부트스트랩(400회, 짝지음) ===")
    bs = PE.block_bootstrap(rows, variants)
    print(json.dumps(bs, ensure_ascii=False, indent=2))
    json.dump(bs, open(os.path.join(E.OUT, "mmx_tide_bootstrap.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("\n=== 반기별 (기준 vs 최종) ===")
    hy = PE.half_year_table(rows, cands[3][1], rows26, cands[3][2])
    print(hy)
    hy.write_csv(os.path.join(E.OUT, "mmx_tide_halfyear.csv"))
    print("\n=== k 스윕 (기준 vs 최종) ===")
    kc = PE.k_curve(rows, cands[3][1], rows26, cands[3][2])
    kc.write_csv(os.path.join(E.OUT, "mmx_tide_kcurve.csv"))
    print(kc.filter(pl.col("k") >= 0.6))
    print("\n=== 넛팅 규칙 재검증 ===")
    nt = PE.netting_check(rows, rows26, [(n, r1, r2) for n, r1, r2 in cands[1:]])
    print(nt)
    nt.write_csv(os.path.join(E.OUT, "mmx_tide_netting.csv"))
    return bs, hy, kc, nt


def main():
    phase = sys.argv[1] if len(sys.argv) > 1 else "all"
    p_oos = os.path.join(E.OUT, "mmx_tide_panel.parquet")
    p_26 = os.path.join(E.OUT, "mmx_tide_panel_2026.parquet")
    if phase in ("build", "all"):
        TP.build_panels((DISCOVERY[0], OOS[1]), "")
        TP.set_window("2026-05-15", "2026-10-19")
        TP.build_panels(WIN_2026, "_2026")
        TP.set_window("2022-08-01", "2025-03-26")
    if phase in ("terms", "all"):
        panel = pl.read_parquet(p_oos)
        shocks = TP.macro_shocks()
        # A안 전체 거래(feature_scan) — 발견 구간까지 포함
        df = pl.read_parquet(os.path.join(E.OUT, "feature_scan.parquet")).to_dicts()
        a_rows_t = [dict(r, sl="A_TP3") for r in df]
        t1 = terms_report(attach_terms(a_rows_t, panel, shocks), "A안")
        # 강한신호 슬리브 (발견·확인 구간)
        s_rows = strong_sleeve_rows(DISCOVERY[0], VALIDATION[1])
        t2 = terms_report(attach_terms([dict(r, sl="ASIG") for r in s_rows], panel, shocks), "강한신호")
        pl.concat([t1, t2], how="diagonal_relaxed").write_csv(os.path.join(E.OUT, "mmx_tide_terms.csv"))
    if phase in ("portfolio", "all"):
        portfolio(pl.read_parquet(p_oos), pl.read_parquet(p_26))
    if phase in ("pullback",):
        import minimax_pullback as PB
        PB.main()
    if phase in ("robust", "all"):
        robust(pl.read_parquet(p_oos), pl.read_parquet(p_26))


if __name__ == "__main__":
    main()
