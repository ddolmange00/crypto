"""ZONE3-SP v1 지지 눌림 섀도우 엔진(2026-10-28, 정민님 "ㄱ" — 상승 장세 지지 눌림 매수 · 4H 스윙 추적 · 20배 · 3묶음).

무엇: 메이저 4종(BTC·ETH·SOL·XRP) 15분 마감마다, 상승 장세(일봉 > EMA50 ∧ 4H 추세 +1)에서 가격이 가장 가까운 주요 지지 구간
  (4H·1D·1H 매물대·피벗·기간 고저·FVG 를 합친 폭 제한 구간) 위로 천천히 내려오면 구간 상단에 지정가 매수를 24시간 건다
  (1 ATR4H 위로 멀어지면 취소). 손절 = 구간 하단 − 1 ATR1H · +1R 에 본전(PLAN_AT 뒤 체결 = +2R 에 평단 + 0.3 %) → 4H 마감마다 확정 4H 스윙 저점 − 0.1 ATR4H 로
  올림(올리기만) · 최대 30일. 종목당 같은 방향 최대 3묶음. 크기 = 체결 때 청산 기준 계좌의 2 % 증거금 × 20배(손절폭 ≥ 4.5 % 면
  강제청산 거리 안이라 건너뜀). BTC 1년 고점 대비 −50.7 % 이하 · 자기 30일 저점 대비 +34.7 % 초과면 걸지 않는다.
  가상 체결만 — 주문·서명·계좌 경로 없음.
근거: pipeline/results/session_20261028_zone3_presplit_engine.md §22-2(확정 규칙) · §23-1(20배 크기).
계산: scripts/research/zone3_sp.py(연구와 같은 함수 — 구간·장세·판정·분 단위 추적). 매 실행 평가 시작(ANCHOR)부터 결정적으로
  다시 계산하고 직전 상태와 비교해 새 사건만 원장에 붙인다. 레이크 뒤 최근분은 terdien_v2_live_data 공개 REST 캐시.
저장(소유 = 이 스크립트, ARCHITECTURE §3 행 z3):
  data/runtime_v3/zone3_sp/ledger.jsonl — 대기·취소·진입·건너뜀·청산·수정 사건 추가 전용(수정·삭제 없음) · 상한 50MB(넘으면 오류)
  data/runtime_v3/zone3_sp/state.json  — 마지막 계산 결과(덮어쓰기 · 원장과 데이터로 다시 만들 수 있음)
  data/runtime_v3/deskfeed/zone3_sp/<SYM>.json · model.json · book.json · commander.json — 데스크 차트 표식·성적·계좌(덮어쓰기)
켜기: 기본 꺼짐. 켜기·끄기 = --enable / --disable(정민님 승인). 주기 = crypto_desk_feed.run_side_feeds 5분 분리 실행(--once), 잠금으로 하나.
사용: python/.venv/Scripts/python.exe scripts/ops/crypto_zone3_sp.py --once [--status] [--root <격리 폴더>] [--no-refresh]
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

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "research")); sys.path.insert(0, str(ROOT / "scripts" / "ops"))
import edge_scan as E  # noqa: E402
import support_ladder_diag as DG  # noqa: E402
import terdien_v2_live_data as LD  # noqa: E402
import zone3 as Z3  # noqa: E402
import zone3_sp as SP  # noqa: E402

V, Z = Z3.V, Z3.Z
SYMS = ("BTC", "ETH", "SOL", "XRP")    # BTC 먼저(BTC 1년 고점 대비 조건)
PLAN_AT = "2026-10-29T15:00"           # UTC = 10-30 00:00 KST. 이 시각 뒤 체결부터 본절 +2R · 평단 + 0.3 %(정민님 10-29 BTC 묶음, 세션 §41) — 그 전 거래는 그대로
ANCHOR = "2026-05-15"                  # 평가 시작 = VAL-V3-01 잠금(2025-10-01~2026-05-14) 뒤. 예열은 읽기만(잠금 규칙 eval)
WARMUP_DAYS = Z3.WARMUP_DAYS           # 120 — 연구와 같은 예열(같은 구간·같은 결과)
EQUITY0 = 10_000.0
PASS_RULE = dict(min_n=100, avg_r_gt=0.0, t_ge=2.0)   # unverified initial — 정상 해 하루 1.1~1.3건(§23-1) → 약 3개월
LEDGER_CAP = 50 * 10**6
MIN, DAY = 60 * 10**6, 86400 * 10**6
US = lambda d: int(np.datetime64(d, "us").astype(np.int64))  # noqa: E731


def paths(root: Path):
    work, feed = root / "data" / "runtime_v3" / "zone3_sp", root / "data" / "runtime_v3" / "deskfeed" / "zone3_sp"
    return dict(work=work, ledger=work / "ledger.jsonl", state=work / "state.json", lock=work / "engine.lock", desired=work / "desired.json",
                feed=feed, on=feed / "on.json", cmd=feed / "commander.json", book=feed / "book.json", model=feed / "model.json")


def is_on(P) -> bool:
    """운영 의사(커맨더 켜기·끄기). 파일이 없으면 꺼짐 — 켜기는 정민님 승인 뒤 --enable."""
    return P["desired"].exists() and bool(json.loads(P["desired"].read_text(encoding="utf-8")).get("on", False))


def set_on(P, on: bool, reason: str):
    write_json(P["desired"], dict(on=on, at=int(time.time()), reason=reason))
    if on:
        write_json(P["on"], dict(on=True, at=int(time.time()), note="다음 데스크 피드 실행(5분 안)부터 계산"))
    else:
        P["on"].unlink(missing_ok=True)
    print(f"지지 눌림 섀도우 엔진 {'켜짐' if on else '꺼짐'} — {reason}")


def write_json(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True); tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, default=float), encoding="utf-8"); os.replace(tmp, p)


# ------------------------------------------------------------------ 자료(연구 zone3.features 중 이 규칙이 읽는 것만 — 같은 함수)
def lake_last(syms):
    import duckdb
    con = duckdb.connect(); out = {}
    for s in syms:
        try:
            v = con.execute(f"select max(epoch_us(open_time)) from read_parquet('{E.lake(s)}/{s}/bars_1m/year=2026/*/*.parquet')").fetchone()[0]
            if v:
                out[s] = int(v)
        except Exception:  # noqa: BLE001 — 레이크에 없으면 캐시 창 전체를 REST 로
            pass
    return out


def features(sym: str, now: int) -> dict:
    E.LIVE_TOPUP = LD.bars_topup
    E.START, E.END, E.WARMUP_DAYS = ANCHOR, str(np.datetime64(now + DAY, "us"))[:10], WARMUP_DAYS
    m1 = E.load_1m(sym).filter(pl.col("t") < now // MIN * MIN)   # 진행 중인 1분봉 제외
    bars = {u: V.resample(m1, u) for u in ("1h", "4h", "1d", "1w", "1mo")}
    oi_a, oi_v = Z.load_series(sym, "open_interest_hist_1m", "sum_open_interest_e8", "open_time")
    P = {u: V.tf_panel(bars[u], oi_a, oi_v) for u in bars}
    SW = {u: V.swing_index(P[u], V.SWING_K[u]) for u in ("1h", "4h", "1d", "1w")}
    p1 = P["1h"]
    return {"sym": sym, "ts": p1["close_t"].astype(np.int64), "a1": p1["atr"], "lv": Z3.levels_of(m1, P, SW, bars),
            "p4h": P["4h"], "sw4h": SW["4h"], "p1d": P["1d"], "m1": {x: m1[x].to_numpy() for x in ("t", "o", "h", "l", "c")},
            "bars15": V.resample(m1, "15m").select("close_t", "c")}


# ------------------------------------------------------------------ 계산 · 계좌
def compute_all(now: int):
    evs, last_end, btc, now_st = [], {}, None, {}
    for sym in SYMS:
        f = features(sym, now)
        if len(f["m1"]["t"]) < 1440:
            continue
        if sym == "BTC":
            btc = DG.d1_series(f)
        if btc is None:
            raise RuntimeError("BTC 자료 없음 — BTC 1년 고점 조건을 계산할 수 없다")
        e_, now_st[sym] = SP.compute(sym, f, btc, US(ANCHOR), t_rule=US(PLAN_AT))
        evs += e_
        last_end[sym] = int(f["m1"]["t"][-1]) + MIN
    return evs, last_end, now_st


def verdict(tl: dict) -> str:
    p = PASS_RULE
    if tl["n"] < p["min_n"]:
        return f"판정 전({p['min_n']}건 미만)"
    return "통과" if (tl["avg_r"] or 0) > p["avg_r_gt"] and (tl["t"] or 0) >= p["t_ge"] else "불합격"


# ------------------------------------------------------------------ 원장
def append(P, ev):
    if P["ledger"].exists() and P["ledger"].stat().st_size > LEDGER_CAP:
        raise RuntimeError(f"원장 {P['ledger'].stat().st_size / 1e6:.0f}MB > 상한")
    with open(P["ledger"], "a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False, default=float) + "\n")


SLIM = ("id", "sym", "t_arm", "zone_lo", "zone_hi", "limit", "stop0", "stop_pct", "away", "t_expire", "a1", "a4", "btc_ath", "rally30")


def diff_events(prev: list[dict], cur: list[dict], taken: dict, now: int, started: int) -> list[dict]:
    """직전 계산과 비교한 새 사건. taken = 계좌가 받은 체결(id → 증거금 등), 나머지 체결은 3묶음 초과·강제청산 거리로 건너뜀."""
    pv = {x["id"]: x for x in prev}; ev = []
    for x in cur:
        o = pv.get(x["id"]); slim = {k: x.get(k) for k in SLIM}
        live = x.get("t_fill", x["t_arm"]) >= started
        if x["status"] == "pending" and o is None:
            ev.append(dict(kind="pending", at=now, live=live, **slim))
        if x["status"] == "cancelled" and o is not None and o["status"] == "pending":
            ev.append(dict(kind="cancel", at=now, live=live, id=x["id"], sym=x["sym"]))
        if x["status"] in ("open", "closed") and (o is None or o["status"] in ("pending", "cancelled")):
            tk = taken.get(x["id"])
            if tk is None:
                ev.append(dict(kind="skip", at=now, live=live, **slim, t_fill=x["t_fill"],
                               why="강제청산 거리(손절폭 ≥ 4.5 %)" if x["liq_skip"] else "3묶음 가득"))
            else:
                ev.append(dict(kind="open", at=now, live=live, **slim, t_fill=x["t_fill"], entry=x["entry"],
                               margin=tk.get("margin"), notional=tk.get("notional"), risk_money=tk.get("risk_money")))
        if x["status"] == "closed" and x["id"] in taken and (o is None or o["status"] != "closed"):
            tk = taken[x["id"]]
            ev.append(dict(kind="close", at=now, live=live, id=x["id"], sym=x["sym"], t_exit=x["t_exit"], exit_px=x["exit_px"], why=x["why"],
                           r=x["r"], pnl=tk.get("pnl")))
        elif x["status"] == "closed" and o is not None and o["status"] == "closed" and abs(o["r"] - x["r"]) > 1e-6:
            ev.append(dict(kind="revise", at=now, id=x["id"], r_before=o["r"], r_after=x["r"], note="자료 보정으로 결과가 바뀜"))
    cur_ids = {x["id"] for x in cur}
    for o in prev:
        if o["id"] not in cur_ids and o["status"] in ("open", "closed", "pending"):
            ev.append(dict(kind="revise", at=now, id=o["id"], note="재계산에서 사라짐(자료 보정)", before=o["status"]))
    return ev


# ------------------------------------------------------------------ 데스크 · 커맨더
def desk_mark(x: dict, tk: dict | None, started: int) -> dict:
    """차트 표식 한 개(시각 = 초). 돌파 엔진 표식과 같은 모양 — box = 지지 구간(걸린 시각 ~ 체결·취소·만료)."""
    s = lambda us: int(us // 10**6)  # noqa: E731
    replay = x["status"] != "pending" and x.get("t_fill", x["t_arm"]) < started
    st = {"pending": "대기", "open": "진행 중"}.get(x["status"], x.get("why") or "끝남")
    t_box_end = x.get("t_fill") or x["t_expire"]
    m = dict(sig="SP", group="SP", name="지지 눌림", long=True, t=s(x.get("t_fill", x["t_arm"])), grade="재생" if replay else "고정", z=None, B=None,
             status=st, replay=replay, taken=tk is not None, size=100 * SP.MARGIN_FRAC * SP.LEVERAGE * x["stop_pct"], lev=SP.LEVERAGE,
             margin_pct=100 * SP.MARGIN_FRAC,
             box=dict(t0=s(x["t_arm"]), t1=s(t_box_end), hi=x["zone_hi"], lo=x["zone_lo"]),
             entry=x["limit"], stop=x["stop0"], target=None, r=x.get("r") if x["status"] == "closed" else None,
             mtm_r=x.get("r") if x["status"] == "open" else None)
    if x["status"] == "pending":
        m.update(trigger=x["limit"], cancel=x["away"], expire_t=s(x["t_expire"]))
        return m
    R = x["entry"] - x["stop0"]
    m.update(fill_t=s(x["t_fill"]), exit_t=s(x["t_exit"]) if x.get("t_exit") else None, exit_px=x.get("exit_px"),
             path=[[s(t), v] for t, v in x["path"]], adds=[],
             trail=dict(kind="swing4h", arm=x["entry"] + R, now=x["sl_now"] if x["status"] == "open" else None, be=x["breakeven"]))
    if tk is not None and "margin" in tk:
        m.update(margin=tk["margin"], notional=tk["notional"], pnl=tk.get("pnl"), pnl_open=tk.get("pnl_open"))
    return m


def write_desk(P, evs, taken, started, last_end, tl, tl_replay, now, now_st):
    show = [x for x in evs if x["status"] == "pending" or x["id"] in taken]
    for sym in SYMS:
        ms = sorted([desk_mark(x, taken.get(x["id"]), started) for x in show if x["sym"] == sym], key=lambda m: m["t"])
        write_json(P["feed"] / f"{sym}.json", dict(at=now // 10**6, data_end=last_end.get(sym, 0) // 10**6, line=[], marks=ms, sources={}))
    write_json(P["model"], dict(at=now // 10**6, spec=SP.SPEC, engine="zone3_sp", started_at=started // 10**6, anchor=ANCHOR,
                                tally=dict(tl, equity=tl["equity"] / tl["equity0"], verdict=verdict(tl)),
                                replay=dict(tl_replay, equity=tl_replay["equity"] / tl_replay["equity0"]), pass_rule=PASS_RULE,
                                now={k: dict(v, t=v.get("t", 0) // 10**6) for k, v in now_st.items()},
                                rule=dict(leverage=SP.LEVERAGE, margin_frac=SP.MARGIN_FRAC, stack=SP.STACK, liq_dist=SP.LIQ_DIST,
                                          btc_ath_min=SP.BTC_ATH_MIN, rally30_max=SP.RALLY30_MAX, life_h=SP.LIFE_MIN // 60, hold_d=SP.HOLD_MIN // 1440)))
    # 계좌(홈 화면): 엔진 시작 뒤 체결만 돈으로 센다. 시작 전 체결은 재생(차트에만).
    live = [t for t in taken.values() if "margin" in t]
    pos = [dict(id=t["id"], sym=t["sym"], side="롱", entry=t["entry"], stop_now=t["sl_now"], mark_px=t["mark_px"], t_mark=t["t_mark"] // 10**6,
                t_fill=t["t_fill"] // 10**6, margin=t["margin"], notional=t["notional"], lev=SP.LEVERAGE, qty=t["notional"] / t["entry"],
                pnl=t["pnl_open"], r=t["r"], breakeven=t["breakeven"], zone_lo=t["zone_lo"], zone_hi=t["zone_hi"], stop0=t["stop0"],
                risk_money=t["risk_money"], risk_pct=100 * SP.MARGIN_FRAC * SP.LEVERAGE * t["stop_pct"])
           for t in live if t["status"] == "open"]
    fills = []
    for t in live:
        fills.append(dict(t=t["t_fill"] // 10**6, id=t["id"], sym=t["sym"], kind="진입", px=t["entry"], qty=t["notional"] / t["entry"],
                          notional=t["notional"], pnl=None, why="지정가 체결"))
        if t["status"] == "closed":
            fills.append(dict(t=t["t_exit"] // 10**6, id=t["id"], sym=t["sym"], kind="청산", px=t["exit_px"], qty=t["notional"] / t["entry"],
                              notional=t["notional"] * t["exit_px"] / t["entry"], pnl=t["pnl"], r=t["r"], why=t["why"], entry=t["entry"],
                              t_fill=t["t_fill"] // 10**6, margin=t["margin"]))
    fills.sort(key=lambda f: f["t"], reverse=True)
    curve, eq = [[started // 10**6, EQUITY0]], EQUITY0
    for t in sorted([t for t in live if t["status"] == "closed"], key=lambda t: t["t_exit"]):
        eq += t["pnl"]; curve.append([t["t_exit"] // 10**6, eq])
    pend = [dict(id=x["id"], sym=x["sym"], limit=x["limit"], stop0=x["stop0"], stop_pct=x["stop_pct"], zone_lo=x["zone_lo"], zone_hi=x["zone_hi"],
                 away=x["away"], t_arm=x["t_arm"] // 10**6, t_expire=x["t_expire"] // 10**6, liq_skip=x["liq_skip"])
            for x in evs if x["status"] == "pending"]
    replay_open = [dict(id=x["id"], sym=x["sym"], entry=x["entry"], stop_now=x["sl_now"], stop0=x["stop0"], mark_px=x["mark_px"], r=x["r"],
                        breakeven=x["breakeven"], t_fill=x["t_fill"] // 10**6)
                   for x in taken.values() if x["status"] == "open" and "margin" not in x]
    write_json(P["book"], dict(at=now // 10**6, started_at=started // 10**6, equity0=EQUITY0, equity=tl["equity"], open_pnl=tl["open_pnl"],
                               nav=tl["equity"] + tl["open_pnl"], margin_used=tl["margin_used"], ret=tl["ret"], dd_closed_basis=tl["dd_closed_basis"],
                               lev=SP.LEVERAGE, margin_frac=SP.MARGIN_FRAC, positions=pos, pending=pend, replay_open=replay_open,
                               fills=fills[:2000], curve=curve, data_end={k: v // 10**6 for k, v in last_end.items()}))  # fills = 최근 1,000거래(체결 2줄/거래), 전부는 원장


def write_commander(P, evs, taken, tl, now, now_st):
    f = lambda v, fmt: "—" if v is None else fmt.format(v)  # noqa: E731
    kst = lambda us: time.strftime("%m-%d %H:%M", time.localtime(us / 10**6))  # noqa: E731
    summary = [dict(k="판정", v=verdict(tl)), dict(k="엔진 시작 뒤 청산", v=f"{tl['n']}건 (판정 {PASS_RULE['min_n']}건)"),
               dict(k="평균 R · t", v=f"{f(tl['avg_r'], '{:+.2f}R')} · {f(tl['t'], '{:.2f}')}"), dict(k="승률", v=f(tl["win"], "{:.0%}")),
               dict(k="계좌 (청산 기준)", v=f"${tl['equity']:,.0f} ({100 * tl['ret']:+.1f}%) · 낙폭 {tl['dd_closed_basis']:.0%}"),
               dict(k="열린 거래 평가", v=f"{tl['open']}개 · ${tl['open_pnl']:+,.0f}"),
               dict(k="크기", v=f"진입당 증거금 {100 * SP.MARGIN_FRAC:.0f}% × {SP.LEVERAGE:.0f}배 · 종목당 {SP.STACK}묶음")]
    rows = []
    for sym in SYMS:
        mine = [x for x in evs if x["sym"] == sym]
        op_all = [taken[x["id"]] for x in mine if x["status"] == "open" and x["id"] in taken]
        op, rp = [o for o in op_all if "margin" in o], [o for o in op_all if "margin" not in o]   # 계좌 · 재생(엔진 시작 전 체결, 묶음 자리만 차지)
        pe = [x for x in mine if x["status"] == "pending"]
        last = max((taken[x["id"]] for x in mine if x["status"] == "closed" and x["id"] in taken), key=lambda x: x["t_exit"], default=None)
        state = " · ".join(([f"진행 {len(op)}묶음 {sum(o['r'] for o in op):+.2f}R"] if op else []) + ([f"재생 {len(rp)}묶음(계좌 밖)"] if rp else [])
                            + ([f"대기 {len(pe)}"] if pe else [])) or f"없음 — {now_st.get(sym, {}).get('reason', '자료 없음')}"
        px = " / ".join(f"{o['entry']:.6g}" for o in op_all) or (" / ".join(f"{p['limit']:.6g} 지정가" for p in pe) or "—")
        stop = " / ".join(f"{o['sl_now']:.6g}" for o in op_all) or (" / ".join(f"{p['stop0']:.6g}" for p in pe) or "—")
        rows.append(dict(sym=sym, state=state, px=px, stop=stop, risk=f"{100 * SP.MARGIN_FRAC:.0f}%×{SP.LEVERAGE:.0f}",
                         last="—" if last is None else f"{kst(last['t_exit'])} {last['why']} {last['r']:+.2f}R{'' if 'margin' in last else ' (재생)'}"))
    write_json(P["cmd"], dict(at=now // 10**6, summary=summary, symbols=rows))
    if is_on(P):  # 실행 도중 꺼졌으면 탐침을 되살리지 않는다
        write_json(P["on"], dict(on=True, at=now // 10**6))


# ------------------------------------------------------------------ 실행
def run(P, refresh=True, asof: int | None = None):
    P["work"].mkdir(parents=True, exist_ok=True)
    prev = json.loads(P["state"].read_text(encoding="utf-8")) if P["state"].exists() else dict(events=[], started_at=None)
    now = asof or int(time.time() * 10**6)
    status = LD.refresh(list(SYMS), lake_last(SYMS)) if refresh else {}
    t0 = time.time()
    evs, last_end, now_st = compute_all(now)
    started = prev["started_at"] or now
    taken_l, tl = SP.book(evs, started, EQUITY0)
    _, tl_replay = SP.book(evs, US(ANCHOR), EQUITY0)
    taken = {t["id"]: t for t in taken_l}
    ev = diff_events(prev["events"], evs, taken, now, started)
    for e_ in ev:
        append(P, e_)
    write_json(P["state"], dict(at=now, started_at=started, spec=SP.SPEC, events=evs, last_end=last_end,
                                refresh={k: v for k, v in status.items() if v != "ok"}))
    write_desk(P, evs, taken, started, last_end, tl, tl_replay, now, now_st)
    write_commander(P, evs, taken, tl, now, now_st)
    n_st = {k: sum(x["status"] == k for x in evs) for k in ("pending", "open", "closed", "cancelled")}
    print(f"{time.strftime('%m-%d %H:%M')} 사건 {len(evs)} {n_st} · 계좌 체결 {len(taken)} · 새 원장 {len(ev)} · 열림(계좌) {tl['open']} · "
          f"엔진 시작 뒤 청산 {tl['n']} · 계산 {time.time() - t0:.0f}s · 자료 끝 {min(last_end.values()) // 10**6 if last_end else 0}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true"); ap.add_argument("--status", action="store_true")
    ap.add_argument("--root", default=str(ROOT), help="저장 루트(격리 시험용 — 기본 = 저장소)")
    ap.add_argument("--no-refresh", action="store_true", help="REST 보충 없이 캐시만(시험용)")
    ap.add_argument("--enable", action="store_true", help="켜기(커맨더센터)"); ap.add_argument("--disable", action="store_true", help="끄기(커맨더센터)")
    ap.add_argument("--reason", default="수동")
    ap.add_argument("--asof", help="시험용: 이 시각(KST, 'YYYY-MM-DD HH:MM')까지 자료로 계산 — 격리 --root 에서만")
    a = ap.parse_args(); P = paths(Path(a.root))
    if a.enable or a.disable:
        set_on(P, bool(a.enable), a.reason); return 0
    if a.status:
        print(json.dumps(json.loads(P["model"].read_text(encoding="utf-8"))["tally"], ensure_ascii=False, indent=1)); return 0
    asof = None
    if a.asof:
        if Path(a.root).resolve() == ROOT:
            raise SystemExit("--asof 는 격리 --root 에서만(운영 원장에 과거 시점 계산을 쓰지 않는다)")
        asof = int(time.mktime(time.strptime(a.asof, "%Y-%m-%d %H:%M")) * 10**6)
    P["work"].mkdir(parents=True, exist_ok=True)
    if not is_on(P):
        P["on"].unlink(missing_ok=True)
        print(f"{time.strftime('%m-%d %H:%M')} 꺼짐 — 건너뜀(켜기 = --enable)", flush=True); return 0
    try:
        fd = os.open(P["lock"], os.O_CREAT | os.O_EXCL)
    except FileExistsError:
        if time.time() - P["lock"].stat().st_mtime < 30 * 60:
            print("다른 실행 중 — 건너뜀"); return 0
        P["lock"].unlink(); fd = os.open(P["lock"], os.O_CREAT | os.O_EXCL)  # 30분 넘은 잠금 = 죽은 실행
    try:
        run(P, refresh=not a.no_refresh and not asof, asof=asof)
        return 0
    finally:
        os.close(fd); P["lock"].unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
