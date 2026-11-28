"""BTC 일봉 20일 신저가 숏 섀도우 엔진(2026-10-29, 정민님 "오케이 이거로 가자 반영해둬" — BTC 묶음의 숏).

무엇: BTC 일봉 종가가 일봉 EMA200 아래(하락장)일 때 일봉 종가가 직전 20일 최저가 아래로 마감하면 다음 1분 시가에 숏.
  손절 = 진입가 + 2 × 일봉 ATR(20) · 청산 = 직전 10일 최고가(마감된 일봉)에 닿으면 · 한 번에 하나 · 본절 없음(터틀 원형).
  가상 체결만 — 주문·서명·계좌 경로 없음. 크기·펀딩·계좌는 섞음 계좌(crypto_shadow_mix)가 정한다.
근거: pipeline/results/session_20261028_zone3_presplit_engine.md §35(scripts/research/btc_short_hunt.py T20 · 하락 문) · §41(전환).
계산: 연구 판정 그대로(일봉 = scenario_lab._bars_ohlc 1440분 · ATR = _wilder 20 · EMA200 = edge_scan.ema). 순서도 연구와 같다:
  하락장이 아닐 때의 20일 신저가 이탈도 가상으로 따라가고 그 청산 전까지는 새 신호를 받지 않는다(그 거래 자체는 하지 않음).
  하락 문을 먼저 보면 연구에 없던 5건(2021-05 · 2021-12 · 2023-06 · 2024-07 · 2025-02)이 더 들어오는데 모두 손실이라 평균이
  +0.05R → −0.13R 로 나빠진다(세션 §41-1) — 승인된 결과(§36~§40)와 같은 거래를 내려고 연구 순서를 따른다.
  매 실행 평가 시작(ANCHOR)부터 결정적으로 다시 계산하고 직전 상태와 비교해 새 사건만 원장에 붙인다.
  1분봉 = 레이크 + terdien_v2_live_data 공개 REST 캐시(돌파 엔진이 갱신, 이 엔진은 읽기만 — 묶음 실행기가 --no-refresh 로 부른다).
저장(소유 = 이 스크립트, ARCHITECTURE §3 행 ah):
  data/runtime_v3/turtle_short/ledger.jsonl — 진입·청산·수정 사건 추가 전용(수정·삭제 없음) · 상한 50MB(넘으면 쓰지 않고 오류)
  data/runtime_v3/turtle_short/state.json  — 마지막 계산 결과(덮어쓰기 · 원장과 데이터로 다시 만들 수 있음)
  data/runtime_v3/deskfeed/turtle_short/{BTC.json, model.json, on.json} — 데스크 차트 표식 · 성적(덮어쓰기)
켜기: 기본 켜짐(정민님 10-29 승인). 끄기 = --disable(desired.json).
사용: python/.venv/Scripts/python.exe scripts/ops/crypto_turtle_short.py --once [--status] [--root <격리 폴더>] [--no-refresh]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import polars as pl
from numba import njit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "research")); sys.path.insert(0, str(ROOT / "scripts" / "ops"))
import edge_scan as E  # noqa: E402
import scenario_lab as L  # noqa: E402
import terdien_v2_live_data as LD  # noqa: E402

SYMS = ("BTC",)
ANCHOR = "2026-05-15"                  # 평가 시작 = VAL-V3-01 잠금 뒤(다른 두 엔진과 같음). 예열은 읽기만(잠금 규칙 eval)
WARMUP_DAYS = 225                      # 일봉 EMA200 예열 — 2025-10-02부터 읽음(B08 2025-09-11~10-01 에 닿지 않게, 연구 §35와 같음)
N_IN, N_OUT, STOP_ATR, ATR_N, EMA_N = 20, 10, 2.0, 20, 200   # 터틀 교과서 값(§35 사전 등록, 튜닝 없음)
COST = 0.002                           # 진입 시장가 + 청산 역지정 왕복(연구 C_LOSS 와 같음)
PASS_RULE = dict(min_n=20, avg_r_gt=0.0)   # unverified initial — 해마다 1~6건이라 하락장 한 번이 필요(§41)
LEDGER_CAP = 50 * 10**6
MIN, DAY = 60 * 10**6, 86400 * 10**6
SPEC = "BTC 일봉 20일 신저가 숏 · 하락장(일봉 종가 < EMA200)만 · 손절 2 ATR20 · 10일 고가 닿으면 청산"


def paths(root: Path):
    work, feed = root / "data" / "runtime_v3" / "turtle_short", root / "data" / "runtime_v3" / "deskfeed" / "turtle_short"
    return dict(work=work, ledger=work / "ledger.jsonl", state=work / "state.json", lock=work / "engine.lock", desired=work / "desired.json",
                feed=feed, on=feed / "on.json")


def is_on(P) -> bool:
    """운영 의사. 파일이 없으면 켜짐 — 2026-10-29 정민님 승인으로 가동하는 기본값."""
    return not P["desired"].exists() or bool(json.loads(P["desired"].read_text(encoding="utf-8")).get("on", True))


def write_json(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True); tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, default=float), encoding="utf-8"); os.replace(tmp, p)


def set_on(P, on: bool, reason: str):
    write_json(P["desired"], dict(on=on, at=int(time.time()), reason=reason))
    if on:
        write_json(P["on"], dict(on=True, at=int(time.time()), note="다음 데스크 피드 실행(5분 안)부터 계산"))
    else:
        P["on"].unlink(missing_ok=True)
    print(f"20일 신저가 숏 섀도우 엔진 {'켜짐' if on else '꺼짐'} — {reason}")


# ------------------------------------------------------------------ 분 단위 추적(연구 btc_short_hunt.turtle_walk + 열린 상태)
@njit(cache=True)
def turtle_live(mo, mh, mc, j, e, stop, lvl, end, cost):
    """j 분 시가 숏. 손절(고정) 또는 직전 N_OUT 일 고가(lvl, 분마다) 중 먼저 닿는 것.
    반환 (상태 1 청산 · 0 열림, R, 마지막 인덱스, 청산가 또는 지금가). 열림의 R = 지금가로 닫았다고 할 때(비용 포함)."""
    rr = (stop - e) / e
    for q in range(j, end):
        lv = min(stop, lvl[q])
        if mh[q] >= lv:
            x = lv if q == j else max(lv, mo[q])
            return 1, ((e - x) / e - cost) / rr, q, x
    x = mc[end - 1]
    return 0, ((e - x) / e - cost) / rr, end - 1, x


def load_m1(sym, now):
    E.LIVE_TOPUP = LD.bars_topup
    E.START, E.END, E.WARMUP_DAYS = ANCHOR, str(np.datetime64(now + DAY, "us"))[:10], WARMUP_DAYS
    m = E.load_1m(sym)
    return m.filter(pl.col("t") < now // MIN * MIN)  # 진행 중인 1분봉 제외


def compute(sym, m1):
    mt = m1["t"].to_numpy()
    mo, mh, mc = (m1[x].to_numpy() for x in ("o", "h", "c"))
    n = len(mt)
    last_end = int(mt[-1]) + MIN
    ctD, oD, hD, lD, cD = L._bars_ohlc(m1, 1440)
    done = ctD <= last_end                                    # 마감된 일봉만
    pD = np.concatenate([[cD[0]], cD[:-1]])
    atr = L._wilder(np.maximum(hD - lD, np.maximum(abs(hD - pD), abs(lD - pD))), ATR_N)
    ema = E.ema(cD, EMA_N)
    bear = (cD < ema) & (np.arange(len(cD)) >= EMA_N)
    low_n = pl.Series(lD).rolling_min(N_IN).shift(1).to_numpy()
    hi_out = pl.Series(hD).rolling_max(N_OUT).to_numpy()
    qd = np.searchsorted(ctD, mt, side="right") - 1           # 그 분 시작 전에 마감된 마지막 일봉
    lvl = np.where((qd >= 0) & np.isfinite(hi_out[np.clip(qd, 0, None)]), hi_out[np.clip(qd, 0, None)], np.inf)
    t0 = L.US(ANCHOR)
    out, busy, skipped = [], 0, []
    for i in range(N_IN + 1, len(ctD)):
        if not done[i] or ctD[i] < t0 or ctD[i] < busy or not (atr[i] > 0) or not np.isfinite(low_n[i]):
            continue
        if not cD[i] < low_n[i]:
            continue
        j = int(np.searchsorted(mt, ctD[i]))
        if j >= n:
            continue                                          # 다음 분 자료가 아직 없음 — 다음 실행에서
        e = float(mo[j])
        stop = e + STOP_ATR * float(atr[i])
        st, r, xi, x = turtle_live(mo, mh, mc, j, e, stop, lvl, n, COST)
        if not bear[i]:                                       # 하락장 아님 = 거래 안 함, 자리만 가상 청산까지(연구 순서)
            skipped.append(dict(t_sig=int(ctD[i]), until=None if st == 0 else int(mt[xi]) + MIN))
            if st == 0:
                break
            busy = int(mt[xi]) + MIN
            continue
        tr = dict(id=f"T20-{sym}-{int(ctD[i])}", sym=sym, side=-1, t_sig=int(ctD[i]), close_d1=float(cD[i]), low20=float(low_n[i]),
                  ema200=float(ema[i]), atr20=float(atr[i]), t_fill=int(mt[j]), entry=e, stop=stop, stop_pct=(stop - e) / e, r=float(r),
                  exit_level=float(lvl[min(xi, n - 1)]) if np.isfinite(lvl[min(xi, n - 1)]) else None)
        if st == 0:
            tr.update(status="open", mark_px=float(x), t_mark=int(mt[xi]) + MIN)
            out.append(tr)
            break
        tr.update(status="closed", t_exit=int(mt[xi]) + MIN, exit_px=float(x), why="손절" if x >= stop * (1 - 1e-12) else "10일 고가")
        out.append(tr)
        busy = int(mt[xi]) + MIN
    return out, last_end, dict(skipped_recent=skipped[-3:], t=int(ctD[done][-1]) if done.any() else 0, close=float(cD[done][-1]) if done.any() else None,
                               ema200=float(ema[done][-1]) if done.any() else None, low20=float(low_n[done][-1]) if done.any() else None,
                               bear=bool(bear[done][-1]) if done.any() else None)


# ------------------------------------------------------------------ 성적 · 원장 · 데스크
def tally(trades, started):
    cl = [x for x in trades if x["status"] == "closed" and x["t_fill"] >= started]
    r = np.array([x["r"] for x in cl]) if cl else np.array([])
    p = PASS_RULE
    verdict = f"판정 전({p['min_n']}건 미만)" if len(r) < p["min_n"] else ("통과" if r.mean() > p["avg_r_gt"] else "불합격")
    t = float(r.mean() / r.std(ddof=1) * np.sqrt(len(r))) if len(r) > 2 and r.std() > 0 else None
    return dict(n=len(r), avg_r=float(r.mean()) if len(r) else None, t=t, win=float((r > 0).mean()) if len(r) else None,
                open=sum(x["status"] == "open" for x in trades), verdict=verdict)


def append(P, ev):
    if P["ledger"].exists() and P["ledger"].stat().st_size > LEDGER_CAP:
        raise RuntimeError(f"원장 {P['ledger'].stat().st_size / 1e6:.0f}MB > 상한")
    with open(P["ledger"], "a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False, default=float) + "\n")


def diff_events(prev, cur, now, started):
    pv = {x["id"]: x for x in prev}; ev = []
    slim = ("id", "sym", "t_sig", "close_d1", "low20", "ema200", "atr20", "t_fill", "entry", "stop", "stop_pct")
    for x in cur:
        o = pv.get(x["id"]); live = x["t_fill"] >= started
        if o is None:
            ev.append(dict(kind="open", at=now, live=live, **{k: x[k] for k in slim}))
        if x["status"] == "closed" and (o is None or o["status"] != "closed"):
            ev.append(dict(kind="close", at=now, live=live, id=x["id"], sym=x["sym"], t_exit=x["t_exit"], exit_px=x["exit_px"], why=x["why"], r=x["r"]))
        elif x["status"] == "closed" and o is not None and o["status"] == "closed" and abs(o["r"] - x["r"]) > 1e-6:
            ev.append(dict(kind="revise", at=now, id=x["id"], r_before=o["r"], r_after=x["r"], note="자료 보정으로 결과가 바뀜"))
    cur_ids = {x["id"] for x in cur}
    for o in prev:
        if o["id"] not in cur_ids:
            ev.append(dict(kind="revise", at=now, id=o["id"], note="재계산에서 사라짐(자료 보정)", before=o["status"]))
    return ev


def desk_mark(x, started):
    s = lambda us: int(us // 10**6)  # noqa: E731
    replay = x["t_fill"] < started
    return dict(sig="T20", group="T20", name="20일 신저가 숏", long=False, t=s(x["t_fill"]), grade="재생" if replay else "고정", z=None, B=None,
                status="진행 중" if x["status"] == "open" else x["why"], replay=replay, taken=True,
                entry=x["entry"], stop=x["stop"], target=None, r=x["r"] if x["status"] == "closed" else None,
                mtm_r=x["r"] if x["status"] == "open" else None, fill_t=s(x["t_fill"]),
                exit_t=s(x["t_exit"]) if x.get("t_exit") else None, exit_px=x.get("exit_px"), level20=x["low20"], ema200=x["ema200"],
                size=100 * 0.20 * 5.0 * x["stop_pct"],   # 계좌 위험 % = crypto_shadow_mix 증거금 20 % × 5배 × 손절폭(데스크 표시용)
                trail=dict(kind="d10", arm=None, now=x.get("exit_level") if x["status"] == "open" else None, be=False))


def write_desk(P, trades, started, last_end, tl, now_st, now):
    for sym in SYMS:
        ms = sorted([desk_mark(x, started) for x in trades if x["sym"] == sym], key=lambda m: m["t"])
        write_json(P["feed"] / f"{sym}.json", dict(at=now // 10**6, data_end=last_end.get(sym, 0) // 10**6, line=[], marks=ms, sources={}))
    write_json(P["feed"] / "model.json", dict(at=now // 10**6, spec=SPEC, engine="turtle_short", started_at=started // 10**6, anchor=ANCHOR,
                                               tally=tl, pass_rule=PASS_RULE, now={k: dict(v, t=v["t"] // 10**6) for k, v in now_st.items()},
                                               rule=dict(n_in=N_IN, n_out=N_OUT, stop_atr=STOP_ATR, atr_n=ATR_N, ema_n=EMA_N, cost=COST)))
    if is_on(P):  # 실행 도중 꺼졌으면 탐침을 되살리지 않는다
        write_json(P["on"], dict(on=True, at=now // 10**6))


# ------------------------------------------------------------------ 실행
def run(P):
    P["work"].mkdir(parents=True, exist_ok=True)
    prev = json.loads(P["state"].read_text(encoding="utf-8")) if P["state"].exists() else dict(trades=[], started_at=None)
    now = int(time.time() * 10**6)
    trades, last_end, now_st = [], {}, {}
    for sym in SYMS:
        m1 = load_m1(sym, now)
        if m1.height < 1440:
            continue
        tr, le, ns = compute(sym, m1)
        trades += tr; last_end[sym] = le; now_st[sym] = ns
    started = prev["started_at"] or now
    ev = diff_events(prev["trades"], trades, now, started)
    for e_ in ev:
        append(P, e_)
    tl = tally(trades, started)
    write_json(P["state"], dict(at=now, started_at=started, spec=SPEC, trades=trades, last_end=last_end, now=now_st))
    write_desk(P, trades, started, last_end, tl, now_st, now)
    b = now_st.get("BTC", {})
    print(f"{time.strftime('%m-%d %H:%M')} 거래 {len(trades)} · 새 사건 {len(ev)} · 열림 {tl['open']} · 엔진 시작 뒤 청산 {tl['n']} · "
          f"BTC 일봉 {b.get('close')} EMA200 {b.get('ema200') and round(b['ema200'], 1)} 20일 저가 {b.get('low20')} 하락장 {b.get('bear')} · "
          f"자료 끝 {min(last_end.values()) // 10**6 if last_end else 0}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true"); ap.add_argument("--status", action="store_true")
    ap.add_argument("--root", default=str(ROOT), help="저장 루트(격리 시험용 — 기본 = 저장소)")
    ap.add_argument("--no-refresh", action="store_true", help="REST 보충 없이 캐시만(이 엔진은 원래 갱신하지 않음 — 묶음 실행기와 인자를 맞춤)")
    ap.add_argument("--enable", action="store_true", help="켜기"); ap.add_argument("--disable", action="store_true", help="끄기")
    ap.add_argument("--reason", default="수동")
    a = ap.parse_args(); P = paths(Path(a.root))
    if a.enable or a.disable:
        set_on(P, bool(a.enable), a.reason); return 0
    if a.status:
        print(json.dumps(json.loads((P["feed"] / "model.json").read_text(encoding="utf-8"))["tally"], ensure_ascii=False, indent=1)); return 0
    P["work"].mkdir(parents=True, exist_ok=True)
    if not is_on(P):
        P["on"].unlink(missing_ok=True)
        print(f"{time.strftime('%m-%d %H:%M')} 꺼짐 — 건너뜀", flush=True); return 0
    try:
        fd = os.open(P["lock"], os.O_CREAT | os.O_EXCL)
    except FileExistsError:
        if time.time() - P["lock"].stat().st_mtime < 30 * 60:
            print("다른 실행 중 — 건너뜀"); return 0
        P["lock"].unlink(); fd = os.open(P["lock"], os.O_CREAT | os.O_EXCL)  # 30분 넘은 잠금 = 죽은 실행
    try:
        run(P)
        return 0
    finally:
        os.close(fd); P["lock"].unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
