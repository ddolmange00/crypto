"""TERDIEN V2 사양 c 섀도우 신호 엔진(2026-10-25, 정민님 "이번 연구 바탕으로 섀도우에서 돌아갈 전략 코드 수립하고 시그널 엔진 만들어서
넣어놔 · 섀도우에서는 실시간 수집 데이터들로 더 정보 많이 얻으면서 판단").

무엇: 동결 사양(data/research_v3/terdien_v2/shadow_spec/engine_c.json — 모델 3개 sha 대조)으로 4H 마감마다 메이저 12종의
  BASE(4H 48봉 돌파 · 지속 모델 상위 15 %) · ADD(BASE 보유 중 같은 방향 기대값 상위 10 %) · TL(일봉 추세선 돌파) 신호를 내고,
  그 신호를 공개 1분봉으로 앞으로 추적해(가상 체결 — 주문·포지션·섀도우 원장 효과 없음) 결과 R 을 기록한다. 판정 = spec_c.json shadow_pass.
계산: 연구 코드를 그대로 호출(terdien_v2_panel.build · terdien_v2.load/aligned/rank_filter · terdien_v2_levels.events) —
  레이크 뒤 최근분만 terdien_v2_live_data 의 공개 REST 캐시로 잇는다(parity: 겹치는 구간 1분봉 차이 0, OI·펀딩 0, 롱숏비 ≤ 0.03 %).
  패널은 40종목(시장 폭이 학습과 같은 40종목 기준) · 2026-05-15 부터(고정).
신선도 문: 메이저의 마지막 1분봉이 그 4H 마감 1분 전까지 없거나, 40종목 중 시장 폭 계산 종목이 32개 미만이면 그 봉 신호를 내지 않고 사유를 기록.
실시간 판단: OI 변화·테이커 흐름·펀딩·롱숏비 2종(공개 REST)·OKX 청산·호가 20단·하이퍼리퀴드 고래(데스크 피드)를 문헌 사전값으로
  점수화해 진입 여부·크기를 정한다(live_score) — 2026-10-26부터 엔진 하나: 판단이 반대(S ≤ SKIP_S)면 진입 안 함, 아니면 크기 배수. 집계도 하나(tally).
저장(소유 = 이 스크립트):
  data/runtime_v3/terdien_v2/ledger.jsonl — 신호·청산 사건 추가 전용(수정·삭제 없음) · 상한 50MB(넘으면 쓰지 않고 오류)
  data/runtime_v3/terdien_v2/state.json  — 열린 가상 거래·마지막 처리 봉(원장에서 다시 만들 수 있음, 덮어쓰기)
  data/runtime_v3/terdien_v2/panel/       — 이번 실행 패널(덮어쓰기, 40종목 ≈ 150MB)
  data/runtime_v3/deskfeed/terdien_v2/state.json — 데스크용 스냅샷(열린 거래·최근 청산·누적 판정, 덮어쓰기)
  data/runtime_v3/deskfeed/terdien_v2/<SYM>.json · model.json — 데스크 차트 표식·성적 집계(메이저 12종, 덮어쓰기)
  data/runtime_v3/terdien_v2/replay.json — 엔진 시작 전 재생 거래(한 번 생성, 덮어쓰기 없음 · 학습 표본 안이라 성과 아님)
주기: crypto_desk_feed.run_side_feeds 가 5분마다 분리 실행(--once). 새 4H 마감이 없으면 열린 거래 추적만. 잠금 파일로 한 번에 하나.
사용: python/.venv/Scripts/python.exe scripts/ops/crypto_terdien_v2.py --once [--status]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

os.environ["TV2_TF"] = "240"; os.environ["TV2_UNIV"] = "all"; os.environ["TV2_EXTRA"] = "0"; os.environ["TV2_LV_TF"] = "1440"

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import polars as pl  # noqa: E402
from numba import njit  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "research")); sys.path.insert(0, str(ROOT / "scripts" / "ops"))
import edge_scan as E  # noqa: E402
import terdien_v2 as V  # noqa: E402
import terdien_v2_levels as LV  # noqa: E402
import terdien_v2_live_data as LD  # noqa: E402
import terdien_v2_panel as P  # noqa: E402

SPEC_DIR = ROOT / "data" / "research_v3" / "terdien_v2" / "shadow_spec"
WORK = ROOT / "data" / "runtime_v3" / "terdien_v2"
LEDGER, STATE, LOCK = WORK / "ledger.jsonl", WORK / "state.json", WORK / "engine.lock"
FEED = ROOT / "data" / "runtime_v3" / "deskfeed"
OUT_FEED = FEED / "terdien_v2" / "state.json"
H4, MIN, DAY = 240 * 60 * 10**6, 60 * 10**6, 86400 * 10**6
# 패널 시작 고정 = 연구 '최근' 패널과 같은 날(400일 준비 구간 포함) — 시작이 매번 움직이면 주봉 ATR 비율 같은 긴 창 특성이
# 실행마다 달라진다(2026-10-25 대조: 시작 4일 차이에 w1_atr_ratio 0.29, p 0.11). 평가 창은 홀드아웃(B08·VAL) 뒤여야 한다(edge_scan 가드).
ANCHOR, MIN_BREADTH, LEDGER_CAP = "2026-05-15", 32, 50 * 10**6
REPLAY = WORK / "replay.json"  # 데스크 차트용 과거 재생(패널 시작 ~ 엔진 시작, 동결 모델 학습 표본 안 — 성과 아님)
DESK = FEED / "terdien_v2"     # 데스크 문서: <SYM>.json(차트 표식·손익 박스) · model.json(A/B 집계·규칙)


# ------------------------------------------------------------------ 사양·모델
def load_spec():
    eng = json.loads((SPEC_DIR / "engine_c.json").read_text(encoding="utf-8"))
    def model(fn, want):
        p = SPEC_DIR / fn
        got = hashlib.sha256(p.read_bytes()).hexdigest()
        if got != want:
            raise RuntimeError(f"{fn} sha {got[:12]} ≠ 동결 {want[:12]}")
        return joblib.load(p)
    m = dict(base=model(eng["BASE"]["model"]["file"], eng["BASE"]["model"]["sha256"]),
             ev_long=model(eng["ADD"]["models"]["long"]["file"], eng["ADD"]["models"]["long"]["sha256"]),
             ev_short=model(eng["ADD"]["models"]["short"]["file"], eng["ADD"]["models"]["short"]["sha256"]))
    return eng, m


def mat(d, feats):
    X = d.select(feats).to_numpy().astype(np.float32); X[~np.isfinite(X)] = np.nan
    return X


# ------------------------------------------------------------------ 자료
def lake_last(syms):
    import duckdb
    con = duckdb.connect(); out = {}
    for s in syms:
        try:
            v = con.execute(f"select max(epoch_us(open_time)) from read_parquet('{E.lake(s)}/{s}/bars_1m/year=2026/*/*.parquet')").fetchone()[0]
            out[s] = int(v) if v else None
        except Exception:  # noqa: BLE001 — 레이크에 없는 종목은 캐시 창 전체를 REST 로
            out[s] = None
    return {k: v for k, v in out.items() if v}


def build_panels(close_t, every):
    """연구 패널 코드로 [ANCHOR, close_t] 40종목 4H 패널을 엔진 작업 폴더에 만든다."""
    E.LIVE_TOPUP = LD.bars_topup; P.CTX_TOPUP = LD.ctx_topup; P.DVOL_TOPUP = LD.dvol_topup
    P.OUT = str(WORK / "panel"); os.makedirs(P.OUT, exist_ok=True)
    end = str(np.datetime64(close_t, "us"))[:16]
    P.SEGS["live"] = (ANCHOR, end)
    mkt = P.market_series(); built = []
    for s in ["BTC"] + [x for x in every if x != "BTC"]:
        try:
            if P.build(s, "live", mkt):
                built.append(s)
        except Exception as e:  # noqa: BLE001 — 종목 하나 실패는 시장 폭 종목 수로 판정
            print(f"panel {s}: {type(e).__name__}: {str(e)[:120]}", flush=True)
    P.add_btc_relative("live", built)
    return built


# ------------------------------------------------------------------ 신호
def base_signals(d, eng, model):
    b = eng["BASE"]
    x = V.aligned(d.filter(pl.col("brk48") != 0))
    x = x.filter(pl.col("sym").is_in(eng["universe_trade"]) & ~((pl.col("brk48") > 0) & (pl.col("d1_e50") <= b["long_needs_d1_e50_gt"])))
    if x.is_empty():
        return x.with_columns(p=pl.lit(None, pl.Float64))
    x = x.with_columns(p=pl.Series(model.predict_proba(mat(x, b["features"]))[:, 1]))
    sig = V.rank_filter(x, top=b["rank"]["top"], win_days=b["rank"]["win_days"], min_n=b["rank"]["min_n"])
    return sig.with_columns(long=pl.col("brk48") > 0)


def add_signals(d, eng, m):
    a = eng["ADD"]; x = d.filter(pl.col("sym").is_in(eng["universe_trade"])).sort("t")
    X = mat(x, a["features"]); out = {}
    for side, mm in (("l", m["ev_long"]), ("s", m["ev_short"])):
        pr = mm.predict_proba(X); cl = list(mm.classes_); out[side] = (pr[:, cl.index(2)], pr[:, cl.index(0)])
    cost_r = a["cost_round_trip"] / (a["sl_atr"] * x["atr"].to_numpy() / x["c"].to_numpy())
    ev_l = out["l"][0] * a["tp_atr"] / a["sl_atr"] - out["l"][1] - cost_r; ev_s = out["s"][0] * a["tp_atr"] / a["sl_atr"] - out["s"][1] - cost_r
    lg = ev_l >= ev_s; ev = np.where(lg, ev_l, ev_s); t = x["t"].to_numpy(); keep = np.zeros(len(x), bool); lo = 0
    for i in range(len(x)):
        while t[lo] < t[i] - a["win_days"] * V.DAY:
            lo += 1
        h = ev[lo:i]
        if len(h) >= a["min_hist"] and ev[i] > 0:
            keep[i] = ev[i] >= np.quantile(h, 1 - a["top"])
    return x.with_columns(ev=pl.Series(ev), long=pl.Series(lg)).filter(pl.Series(keep))


def tl_signals(eng):
    rows = []
    for s in eng["universe_trade"]:
        ev = LV.events(s, "live")
        if ev is not None:
            rows.append(ev.filter(pl.col("kind") == eng["TL"]["kind"]).with_columns(sym=pl.lit(s), long=pl.col("d") > 0))
    return pl.concat(rows, how="diagonal_relaxed") if rows else None


# ------------------------------------------------------------------ 가상 체결(연구 V.simulate · combo.sim_adds · d1tl 과 같은 규칙, 한 거래씩)
@njit(cache=True)
def walk(mh, ml, mc, j, e, d, sd, td, a, trail_m, cut_r, end):
    """j = 진입 1분 인덱스, e = 진입가. 반환 (상태 0 열림 · 1 손절 · 2 목표 · 4 만료, 청산가, 마지막 인덱스, 최고 유리가)."""
    sl = e - d * sd; tp = e + d * td; best = e; reached = False; k = j
    while k < end:
        if (ml[k] <= sl) if d > 0 else (mh[k] >= sl):
            return 1, sl, k, best
        if (mh[k] >= tp) if d > 0 else (ml[k] <= tp):
            return 2, tp, k, best
        fav = mh[k] if d > 0 else ml[k]
        if (fav - best) * d > 0:
            best = fav
        if (best - e) * d >= cut_r * sd:
            reached = True
        if trail_m > 0 and reached:
            ns = best - d * trail_m * a
            if (ns - sl) * d > 0:
                sl = ns
        k += 1
    return 0, mc[end - 1], end - 1, best


def track(tr, m, eng, cost):
    """열린 가상 거래 하나를 지금까지의 1분봉으로 갱신. tr 은 dict(원장 사건과 같은 키)."""
    mt = m["t"].to_numpy(); mo, mh, ml, mc = (m[k].to_numpy() for k in ("o", "h", "l", "c"))
    j = int(np.searchsorted(mt, tr["t_sig"]))
    if j >= len(mt) or mt[j] != tr["t_sig"]:
        return tr  # 진입 1분봉이 아직 없음(다음 실행)
    d = 1.0 if tr["long"] else -1.0; a = tr["atr"]
    e = tr.get("entry") or float(mo[j]); tr["entry"] = e
    if tr["sleeve"] == "BASE":
        x = eng["BASE"]["exit"]; sd, td, trail, cut, max_min = x["sl_m"] * a, x["tp_m"] * a, x["trail_m"], x["cut_r"], int(x["max_h"] * 60)
    elif tr["sleeve"] == "ADD":
        sd, td, trail, cut, max_min = eng["ADD"]["sl_atr"] * a, eng["ADD"]["tp_atr"] * a, 0.0, 1.0, 48 * 240
    else:
        sd, td, trail, cut, max_min = tr["sd"], tr["td"], 0.0, 1.0, eng["TL"]["hold_days"] * 1440
    end_cap = j + max_min
    if tr.get("t_force_exit"):  # ADD: BASE 청산 때 함께
        end_cap = min(end_cap, int(np.searchsorted(mt, tr["t_force_exit"])))
    end = min(end_cap, len(mt))
    if end <= j:
        if tr.get("t_force_exit") and end_cap <= j:  # BASE 가 ADD 진입 1분 전에 닫힘 → 진입 1분 종가에 동반 청산(combo.sim_adds 와 같음)
            x_ = float(mc[j]); risk = sd / e
            tr.update(status="closed", why="BASE 청산 동반", exit_px=x_, t_exit=int(mt[j] + MIN), mtm_r=float(((x_ - e) / e * d - cost) / risk), best_r=0.0)
            tr["net_r"] = tr["mtm_r"]
        return tr
    w, x_, k, best = walk(mh, ml, mc, j, e, d, sd, td, a, trail, cut, end)
    risk = sd / e
    tr["mtm_r"] = float(((x_ - e) / e * d - cost) / risk); tr["best_r"] = float((best - e) * d / sd)
    if w == 0 and end == end_cap:  # 기간 만료(또는 ADD 강제 청산) — 그 1분 종가
        w = 4 if not tr.get("t_force_exit") or end_cap == j + max_min else 5
    if w:
        tr.update(status="closed", why={1: "손절", 2: "목표", 4: "만료", 5: "BASE 청산 동반"}[w], exit_px=float(x_), t_exit=int(mt[k] + MIN),
                  net_r=tr["mtm_r"])
    return tr


# ------------------------------------------------------------------ 실시간 맥락(기록 전용)
def live_context(sym):
    out = {}
    try:
        b = json.loads((FEED / "book" / f"{sym}.json").read_text(encoding="utf-8"))
        bid = sum(q for _, q in b["b"]); ask = sum(q for _, q in b["a"])
        out["book20_imb"] = (bid - ask) / (bid + ask) if bid + ask else None; out["book_at"] = b.get("at")
    except Exception:  # noqa: BLE001 — 메이저 5종 밖이거나 중계 꺼짐
        pass
    try:
        q = json.loads((FEED / "liq_prints" / f"{sym}.json").read_text(encoding="utf-8"))["sums"]
        out["liq"] = {k: {"long": q[k]["long"], "short": q[k]["short"]} for k in ("h1", "h4", "h24")}
    except Exception:  # noqa: BLE001
        pass
    try:
        w = json.loads((FEED / "hl_whales.json").read_text(encoding="utf-8"))["per_symbol"].get(sym)
        if w:
            out["hl_whale_net_usd"] = w.get("net_usd")
    except Exception:  # noqa: BLE001
        pass
    return out


# ------------------------------------------------------------------ 실시간 판단 층 B(2026-10-25 정민님 "실시간 수집 데이터를 이론적으로 구성해서 판단에 넣어라")
# 연구에 과거 이력이 없어 못 쓴 자료를 문헌 이론으로 점수화해 진입 여부·크기를 정한다. 같은 신호·같은 청산을 A(동결 사양 그대로)와
# 함께 기록하므로 섀도우 결과로 B 가 A 보다 나은지 바로 판정된다. 가중치·척도 = 문헌·관행 사전값(# unverified initial, 튜닝 금지).
#   oi    — 돌파 봉 동안 미결제약정 변화: 가격 돌파 + OI 증가 = 새 포지션 유입(추세 지속), 감소 = 숏커버·청산 주도(약함). 척도 ±2 %/4H
#   flow  — 돌파 봉 테이커 매수−매도 불균형(공격적 주문 흐름이 가격을 이끈다 — Cont·Kukanov·Stoikov 2014 OFI). 척도 ±5 %
#   fund  — 펀딩: 진입 방향으로 과열(8h 0.05 % 이상)이면 붐빔(역방향 위험), 반대 방향 펀딩이면 쏠린 반대편이 연료. 중립 0.01 %
#   g_ls  — 전체 계정 롱숏비(개인 쏠림 역지표): 자기 30일 대비 진입 방향으로 쏠릴수록 감점. 척도 z ±2
#   top_ls— 상위 트레이더 포지션 롱숏비(큰손 방향 추종): 자기 30일 대비. 척도 z ±2
#   liq   — 최근 4시간 청산: 반대편 청산 우세 = 스퀴즈 연료가 터지는 중(돌파 확인), 같은 편 청산 우세 = 반대 압력
#   book  — 호가 20단 불균형(단기 압력, 보유 기간 대비 약해 낮은 가중). 척도 ±0.2
#   whale — 하이퍼리퀴드 상위 지갑 순포지션 방향. 척도 500만 달러
# 판정: 없는 항목은 빼고 가중치 재정규화 → 점수 S ∈ [−1, 1]. S ≤ SKIP_S = 진입 안 함, 아니면 크기 배수 1 + S (0.5~1.5 배).
LIVE_W = dict(oi=0.25, flow=0.25, fund=0.15, g_ls=0.10, top_ls=0.05, liq=0.10, book=0.05, whale=0.05)  # unverified initial
SKIP_S, MULT_LO, MULT_HI, SNAP_MAX_AGE = -0.4, 0.5, 1.5, 30 * 60 * 10**6  # unverified initial


def _at(a, v, t):
    i = int(np.searchsorted(a, t, side="right")) - 1
    return float(v[i]) if i >= 0 and np.isfinite(v[i]) else None


def _z(a, v, t, days=30):
    """t 시점 값의 로그를 직전 days 일(알려진 시각 ≤ t) 분포로 표준화. 표본 < 1일치(288개) 면 None."""
    i1 = int(np.searchsorted(a, t, side="right")); i0 = int(np.searchsorted(a, t - days * DAY))
    x = np.log(v[i0:i1][v[i0:i1] > 0])
    return float((x[-1] - x.mean()) / x.std()) if len(x) >= 288 and x.std() > 0 else None


def live_score(sym, t, long, m, now):
    """신호 시각 t(4H 마감) 기준 실시간 판단 점수. 알려진 시각 ≤ t 인 값만 쓴다(선행 없음).
    호가·청산·고래는 '지금' 스냅샷이라 신호가 방금 마감된 봉일 때(now − t ≤ 30분)만 쓴다."""
    d = 1.0 if long else -1.0; c = {}
    ctx = LD.ctx_topup(sym)
    if "oi" in ctx:
        a, v = ctx["oi"]; x1, x0 = _at(a, v, t), _at(a, v, t - H4)
        if x1 and x0:
            c["oi"] = float(np.clip((x1 / x0 - 1) / 0.02, -1, 1))
    mt = m["t"].to_numpy(); i0, i1 = np.searchsorted(mt, t - H4), np.searchsorted(mt, t)
    if i1 - i0 >= 200 and "tb" in m.columns:
        vv = float(m["v"][int(i0):int(i1)].sum()); tb = float(m["tb"][int(i0):int(i1)].sum())
        if vv > 0:
            c["flow"] = float(np.clip((2 * tb / vv - 1) * d / 0.05, -1, 1))
    if "fund" in ctx:
        f = _at(*ctx["fund"], t)
        if f is not None:
            c["fund"] = float(-np.clip((f * d - 0.0001) / 0.0004, -1, 1))
    for k, sgn in (("g_ls", -1.0), ("top_ls", 1.0)):  # 롱숏비는 종목마다 늘 한쪽으로 치우쳐 있어(BTC 전체 계정 ≈ 2) 자기 30일 분포 대비 z
        if k in ctx:
            z = _z(*ctx[k], t)
            if z is not None:
                c[k] = float(sgn * np.clip(z * d / 2.0, -1, 1))
    if now - t <= SNAP_MAX_AGE:
        lc = live_context(sym)
        if lc.get("book20_imb") is not None:
            c["book"] = float(np.clip(lc["book20_imb"] * d / 0.2, -1, 1))
        q = (lc.get("liq") or {}).get("h4")
        if q and q["long"] + q["short"] > 0:
            opp, same = (q["short"], q["long"]) if long else (q["long"], q["short"])
            c["liq"] = float((opp - same) / (opp + same))
        if lc.get("hl_whale_net_usd") is not None:
            c["whale"] = float(np.clip(lc["hl_whale_net_usd"] * d / 5e6, -1, 1))
    w = sum(LIVE_W[k] for k in c)
    S = float(sum(LIVE_W[k] * c[k] for k in c) / w) if w else 0.0
    take = S > SKIP_S
    return dict(score=S, take=take, mult=float(np.clip(1 + S, MULT_LO, MULT_HI)) if take else 0.0, parts=c, coverage=float(w))


# ------------------------------------------------------------------ 원장·상태
def append(ev):
    if LEDGER.exists() and LEDGER.stat().st_size > LEDGER_CAP:
        raise RuntimeError(f"원장 {LEDGER.stat().st_size/1e6:.0f}MB > 상한")
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False, default=float) + "\n")


def write_json(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True); tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, default=float), encoding="utf-8"); os.replace(tmp, p)


def tally(closed, eng):
    """엔진 하나의 성적(2026-10-26 정민님 "하나를 제대로" — A/B 동시 집계 폐지). 실시간 판단이 진입을 이미 걸렀으므로
    거래 = 실제로 들어간 것만, R = 거래당 기본 위험 1 × 크기 배수. 엔진 시작 전 열린 거래(재생에서 넘겨받음)는 판정 표본이 아님."""
    closed = [dict(c, net_r=c["net_r"] * ((c.get("B") or {}).get("mult") or 1.0)) for c in closed if not c.get("replay")]
    r = np.array([c["net_r"] for c in closed]) if closed else np.array([])
    w = eng["risk"]; eq = [1.0]
    for c in sorted(closed, key=lambda c: c["t_exit"]):
        eq.append(eq[-1] * (1 + w[c["sleeve"]] * c["net_r"]))
    eq = np.array(eq); dd = float((1 - eq / np.maximum.accumulate(eq)).max())
    t = float(r.mean() / r.std() * np.sqrt(len(r))) if len(r) > 1 and r.std() > 0 else None
    return dict(n=len(r), avg_r=float(r.mean()) if len(r) else None, t=t, win=float((r > 0).mean()) if len(r) else None, equity=float(eq[-1]), dd_closed_basis=dd,
                by_sleeve={s: dict(n=int(sum(c["sleeve"] == s for c in closed)), sum_r=float(sum(c["net_r"] for c in closed if c["sleeve"] == s))) for s in ("BASE", "ADD", "TL")},
                verdict=("판정 전(60건 미만)" if len(r) < 60 else ("청산 기준 통과 — 시가평가 낙폭은 연구 sim_book 으로 확인 후 판정" if r.mean() > 0 and (t or 0) >= 2 and dd < 0.60
                 else "불합격 → 사양 a 단독")))


# ------------------------------------------------------------------ 실행
def run(force=False):
    WORK.mkdir(parents=True, exist_ok=True)
    st = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else dict(last_bar=None, open=[], closed=[], started_at=None, skips=[])
    now = int(time.time() * 10**6); close_t = now // H4 * H4
    if now - close_t < 2 * MIN:  # 마감 직후 2분은 아직 마지막 1분봉이 확정 전일 수 있음
        close_t -= H4
    new_bar = force or st["last_bar"] is None or close_t > st["last_bar"]
    if not new_bar and not st["open"]:
        return  # 5분 주기 중 할 일 없음(새 4H 마감도, 추적할 거래도 없음) — 모델·REST 를 건드리지 않는다
    eng, models = load_spec()
    every = P.CORE + P.ALTS; majors = eng["universe_trade"]
    syms_dl = every if new_bar else sorted({t["sym"] for t in st["open"]})
    lk = lake_last(syms_dl) if syms_dl else {}
    status = LD.refresh(syms_dl, lk, full_hist=frozenset(majors)) if syms_dl else {}
    first = min([t["t_sig"] for t in st["open"]] + [st["last_bar"] or close_t]) - DAY
    m_cache = {}

    def m1(sym):
        if sym not in m_cache:
            E.WARMUP_DAYS = 1; E.LIVE_TOPUP = LD.bars_topup
            E.START, E.END = str(np.datetime64(first, "us"))[:10], str(np.datetime64(now + DAY, "us"))[:10]
            m_cache[sym] = E.load_1m(sym)
        return m_cache[sym]

    cands = []
    if new_bar:
        built = build_panels(close_t, every)
        d = V.load("live", every).sort(["sym", "t"])
        # 신선도: 그 종목 REST 보충 성공 + 마지막 1분봉이 마감 1분 전(= 4H 봉의 마지막 1분)까지 있음
        fresh = {s for s in every if status.get(s) == "ok" and max(lk.get(s, 0), LD.last_minute(s)) >= close_t - MIN}
        lo = st["last_bar"] if st["last_bar"] else close_t - 1  # 첫 실행 = 지금 봉부터(앞으로만 판정)
        if len(fresh) < MIN_BREADTH:
            st["skips"].append(dict(t=close_t, why=f"신선한 종목 {len(fresh)} < {MIN_BREADTH}(시장 폭)"))
        else:
            frames = (("BASE", base_signals(d, eng, models["base"])), ("TL", tl_signals(eng)), ("ADD", add_signals(d, eng, models)))
            for sleeve, df in frames:
                if df is None:
                    continue
                for r in df.filter((pl.col("t") > lo) & (pl.col("t") <= close_t)).sort("t").iter_rows(named=True):
                    if r["sym"] not in fresh:
                        st["skips"].append(dict(t=r["t"], sym=r["sym"], sleeve=sleeve, why=f"자료 미달({status.get(r['sym'], '레이크만')})")); continue
                    cands.append((sleeve, r))
            if not REPLAY.exists():  # 데스크 차트용 과거 재생(한 번만): 패널 시작 ~ 엔진 시작 전 신호를 같은 수용·추적 경로로
                carry = write_replay(frames, lo, majors, eng, now)
                for tr in carry:  # 원장에 넘겨받은 사실을 남겨 청산 사건과 짝이 맞게
                    append(dict(kind="carry_open", at=now, **tr, note="엔진 시작 전 신호 · 재생에서 넘겨받아 실시간 추적 · 판정 집계 제외"))
                st["open"] += carry
        st["last_bar"] = close_t; st["started_at"] = st["started_at"] or close_t
        st["last_panel"] = dict(built=len(built), fresh=len(fresh), status={k: v for k, v in status.items() if v != "ok"})
    track_open(st, m1, eng, now)          # 1) 기존 거래를 지금까지 갱신(청산 시각 확정)
    admit(cands, st, m1, eng, now)        # 2) 새 신호를 그 시각에 살아 있던 거래 기준으로 받아들임
    st["skips"] = st["skips"][-200:]
    write_json(STATE, st)
    feed = dict(at=int(time.time()), spec=eng["version"], started_at=st["started_at"], last_bar=st["last_bar"], open=st["open"],
                closed=st["closed"][-100:], tally=tally(st["closed"], eng),
                live_rule=dict(weights=LIVE_W, skip_s=SKIP_S, mult=[MULT_LO, MULT_HI]), skips=st["skips"][-20:], last_panel=st.get("last_panel"),
                pass_rule=eng["pass_rule"])
    write_json(OUT_FEED, feed)
    write_desk_docs(st, eng, majors, feed)
    print(f"bar {str(np.datetime64(st['last_bar'], 'us'))[:16]} · 새 신호 후보 {len(cands)} · 열린 {len(st['open'])} · 청산 누적 {len(st['closed'])} · 새 봉 {new_bar}", flush=True)


def write_replay(frames, lo, majors, eng, now):
    """엔진 시작 전 구간(패널 시작 ~ lo)의 신호를 실시간과 같은 admit·track 으로 재생해 replay.json 에 남긴다(원장 기록 없음, 실시간 판단 층 없음)."""
    cache = {}

    def m1r(sym):
        if sym not in cache:
            E.WARMUP_DAYS = 1; E.LIVE_TOPUP = LD.bars_topup
            E.START, E.END = ANCHOR, str(np.datetime64(now + DAY, "us"))[:10]
            cache[sym] = E.load_1m(sym)
        return cache[sym]
    rc = [(sl, r) for sl, df in frames if df is not None for r in df.filter((pl.col("t") <= lo) & pl.col("sym").is_in(majors)).iter_rows(named=True)]
    sr = dict(open=[], closed=[])
    admit(rc, sr, m1r, eng, now, ledger=False, score=False)
    write_json(REPLAY, dict(at=int(time.time()), until=lo, trades=sr["closed"]))
    return [dict(t, replay=True) for t in sr["open"]]  # 엔진 시작 때 아직 열린 거래 = 실시간으로 이어 추적(판정 집계에서는 제외)


def desk_mark(tr, eng, replay):
    """데스크 TERDIEN 표식 한 개(기존 데스크 문서 모양: 차트 표식 · 손익 박스 · 신호 패널)."""
    a, sl, lg = tr.get("atr") or 0.0, tr["sleeve"], tr["long"]; d = 1.0 if lg else -1.0
    e = tr.get("entry") or tr.get("px_sig")
    trail = None
    if sl == "BASE":
        x = eng["BASE"]["exit"]; sd, td = x["sl_m"] * a, None  # 고정 목표 없음: +cut_r R 이 되면 최고 유리가에서 trail_m ATR 뒤를 따라가는 손절, 상한 tp_m ATR
        if e and a:
            trail = dict(arm=e + d * x["cut_r"] * sd, atr_m=x["trail_m"], cap=e + d * x["tp_m"] * a, cap_r=x["tp_m"] * a / sd)
            if tr.get("status") == "open" and (tr.get("best_r") or 0) >= x["cut_r"]:  # 지금 따라가는 손절(처음 손절보다 불리하게는 안 감)
                ns = e + d * tr["best_r"] * sd - d * x["trail_m"] * a
                trail["now"] = max(e - sd, ns) if lg else min(e + sd, ns)
    elif sl == "ADD":
        sd, td = eng["ADD"]["sl_atr"] * a, eng["ADD"]["tp_atr"] * a
    else:
        sd, td = tr.get("sd"), tr.get("td")
    B = tr.get("B")
    grade = "재생" if replay else ("상" if B and B["mult"] >= 1.2 else "중")
    live = tr.get("status", "closed") == "open"
    return dict(sig=sl, t=int(tr["t_sig"] // 10**6), long=lg, name={"BASE": "돌파", "ADD": "추가 진입", "TL": "추세선 돌파"}[sl],
                group={"BASE": "BASE", "ADD": "ADD", "TL": "TL"}[sl], grade=grade, z=B["score"] if B else None,
                B=B, status="진행 중" if live else ("추적 청산" if tr.get("why") == "손절" and (tr.get("net_r") or 0) > 0 else (tr.get("why") or "끝남")), r=None if live else tr.get("net_r"),
                entry=e, stop=(e - d * sd) if (e and sd) else None, target=(e + d * td) if (e and td) else None,
                exit_t=int(tr["t_exit"] // 10**6) if tr.get("t_exit") else None,
                trail=trail, size=100 * eng["risk"][sl] * (B["mult"] if B and B["take"] else 1.0), taken=True, replay=replay)


def write_desk_docs(st, eng, majors, feed):
    rp = json.loads(REPLAY.read_text(encoding="utf-8"))["trades"] if REPLAY.exists() else []
    for sym in majors:
        ms = [desk_mark(x, eng, True) for x in rp if x["sym"] == sym] + [desk_mark(x, eng, bool(x.get("replay"))) for x in st["closed"] + st["open"] if x["sym"] == sym]
        ms = sorted([m for m in ms if m["entry"] and m["stop"]], key=lambda m: m["t"])
        write_json(DESK / f"{sym}.json", dict(at=int(time.time()), data_end=(st["last_bar"] or 0) // 10**6, line=[], marks=ms, sources={}))
    write_json(DESK / "model.json", dict(at=int(time.time()), spec=eng["version"], started_at=(st["started_at"] or 0) // 10**6, last_bar=(st["last_bar"] or 0) // 10**6,
                                          tally=feed["tally"], live_rule=feed["live_rule"], pass_rule=eng["pass_rule"],
                                          risk=eng["risk"], replay_until=(json.loads(REPLAY.read_text(encoding="utf-8"))["until"] // 10**6) if REPLAY.exists() else None))


def new_trade(sleeve, r):
    tr = dict(id=f"{sleeve}-{r['sym']}-{r['t']}", sleeve=sleeve, sym=r["sym"], t_sig=int(r["t"]), long=bool(r["long"]),
              atr=float(r["atr"]) if sleeve != "TL" else float(r["atrp"] * r["px"]), px_sig=float(r["c"] if sleeve != "TL" else r["px"]),
              status="open", entry=None)
    if sleeve == "TL":
        tr.update(sd=float(r["sd"]), td=float(r["td"]), touches=int(r.get("touches") or 0))
    return tr


def alive(st, sym, sleeve, t, long=None):
    """시각 t 에 살아 있던 같은 종목·묶음 거래(t 이전 신호, 아직 열림 또는 t 이후 청산) — 연구 simulate 의 busy_until · adds_for 의 base 창."""
    return [x for x in st["open"] + st["closed"] if x["sym"] == sym and x["sleeve"] == sleeve and x["t_sig"] < t
            and (long is None or x["long"] == long) and (x.get("status", "closed") == "open" or x["t_exit"] > t)]


def close_event(tr, now, ledger):
    if ledger:
        append(dict(kind="close", at=now, id=tr["id"], sleeve=tr["sleeve"], sym=tr["sym"], long=tr["long"], entry=tr["entry"], exit_px=tr["exit_px"],
                    t_exit=tr["t_exit"], why=tr["why"], net_r=tr["net_r"], best_r=tr.get("best_r"), B=tr.get("B"), live=live_context(tr["sym"])))
    return {k: tr.get(k) for k in ("id", "sleeve", "sym", "long", "t_sig", "entry", "exit_px", "t_exit", "why", "net_r", "B", "atr", "px_sig", "sd", "td", "replay")}


def admit(cands, st, m1, eng, now, ledger=True, score=True):
    """신호를 시간순(같은 시각 BASE → TL → ADD)으로: BASE·TL 은 종목당 1개, ADD 는 같은 방향 BASE 가 살아 있고 ADD 가 없을 때만.
    받아들인 거래는 곧바로 지금까지 추적해 다음 신호가 정확한 청산 시각을 보게 한다."""
    for sleeve, r in sorted(cands, key=lambda x: (x[1]["t"], ["BASE", "TL", "ADD"].index(x[0]))):
        t = int(r["t"]); force = None
        if sleeve in ("BASE", "TL") and alive(st, r["sym"], sleeve, t):
            continue
        if sleeve == "ADD":
            base = alive(st, r["sym"], "BASE", t, bool(r["long"]))
            if not base or alive(st, r["sym"], "ADD", t):
                continue
            force = base[0].get("t_exit") if base[0].get("status", "closed") != "open" else None
        tr = new_trade(sleeve, r)
        tr["B"] = live_score(r["sym"], t, bool(r["long"]), m1(r["sym"]), now) if score else None
        if tr["B"] and not tr["B"]["take"]:  # 실시간 판단이 반대(S ≤ SKIP_S) → 진입하지 않는다(그 BASE 가 없으니 뒤따르는 ADD 도 없음)
            st.setdefault("skips", []).append(dict(t=t, sym=r["sym"], sleeve=sleeve, long=bool(r["long"]), why=f"실시간 판단 {tr['B']['score']:+.2f} ≤ {SKIP_S}"))
            if ledger:
                append(dict(kind="skip_live", at=now, id=tr["id"], sleeve=sleeve, sym=r["sym"], long=bool(r["long"]), B=tr["B"], live=live_context(r["sym"])))
            continue
        if force:
            tr["t_force_exit"] = force
        if ledger:
            feats = eng["BASE"]["features"] if sleeve == "BASE" else (eng["ADD"]["features"] if sleeve == "ADD" else [])
            append(dict(kind="open", at=now, **tr, score=dict(p=r.get("p"), ev=r.get("ev")), risk=eng["risk"][sleeve],
                        features={f: r.get(f) for f in feats}, live=live_context(r["sym"])))
        tr = track(tr, m1(r["sym"]), eng, eng["cost_round_trip"])
        if tr["status"] == "closed":
            st["closed"].append(close_event(tr, now, ledger))
        else:
            st["open"].append(tr)


def track_open(st, m1, eng, now, ledger=True):
    still = []
    for tr in sorted(st["open"], key=lambda t: t["sleeve"] != "BASE"):  # BASE 먼저(ADD 동반 청산 시각)
        if tr["sleeve"] == "ADD" and not tr.get("t_force_exit"):
            b = next((x for x in st["closed"] if x["sym"] == tr["sym"] and x["sleeve"] == "BASE" and x["long"] == tr["long"]
                      and x["t_sig"] < tr["t_sig"] < x["t_exit"]), None)
            if b is not None:
                tr["t_force_exit"] = b["t_exit"]
        tr = track(tr, m1(tr["sym"]), eng, eng["cost_round_trip"])
        if tr["status"] == "closed":
            st["closed"].append(close_event(tr, now, ledger))
        else:
            still.append(tr)
    st["open"] = still


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true"); ap.add_argument("--force", action="store_true"); ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    if a.status:
        print(json.dumps(json.loads(OUT_FEED.read_text(encoding="utf-8"))["tally"], ensure_ascii=False, indent=1)); return 0
    WORK.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL)
    except FileExistsError:
        if time.time() - LOCK.stat().st_mtime < 30 * 60:
            print("다른 실행 중 — 건너뜀"); return 0
        LOCK.unlink(); fd = os.open(LOCK, os.O_CREAT | os.O_EXCL)  # 30분 넘은 잠금 = 죽은 실행
    try:
        run(force=a.force)
        return 0
    finally:
        os.close(fd); LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
