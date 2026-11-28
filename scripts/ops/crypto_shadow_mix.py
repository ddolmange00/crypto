"""섀도우 BTC 묶음 계좌(2026-10-29 정민님 "오케이 이거로 가자 반영해둬" — 세션 §36~§41).

무엇: 세 섀도우 엔진의 마지막 결정적 계산(state.json)에서 BTC 거래만 읽어 **한 계좌**로 합친다. 엔진 판단은 건드리지 않는다(읽기만).
  지지 눌림 롱(crypto_zone3_sp, 본절 +2R → 평단 + 0.3 %) · 돌파 롱(crypto_breakout_v3, 본절 +1R → 진입가 + 0.3 %, 불타기 포함)
  · 일봉 20일 신저가 숏(crypto_turtle_short, 하락장만). 본절 규칙은 각 엔진이 PLAN_AT 뒤 체결부터 적용한다.
  크기 = 배율 5배 고정 · 진입마다 증거금 = 체결 때 청산 기준 계좌 × 20 % · 전략마다 한 번에 1건 · 증거금 합 ≤ 계좌(남은 만큼만, 없으면 건너뜀)
  · 손절폭 ≥ 1/5 − 0.5 %(격리 5배 강제청산 거리)면 건너뜀. 손익 = 증거금 × 5 × (R × 손절폭 − 방향 × 보유 중 펀딩 정산 합) —
  R 은 엔진 값 그대로(수수료 · 불타기 포함, 연구 btc_all_scen.run 과 같은 계산). 펀딩 = 레이크 funding_1m + 공개 REST 캐시
  (terdien_v2/live/BTC/fund.parquet), 롱 지불 · 숏 수취, 열린 포지션 평가에도 반영. 최근 정산이 8시간 10분보다 오래되면 '펀딩 늦음'.
계좌 시작 = PLAN_AT(2026-10-29 15:00 UTC = 10-30 00:00 KST), $10,000 — 그 전 체결은 재생(같은 계산으로 ANCHOR 부터, 참고만).
  옛 섞음 계좌(10-26 17:03 시작, 4종목) 마지막 사본 = deskfeed/shadow_mix/archive_20261029/ · 세션 §41.
저장(소유 = 이 스크립트, ARCHITECTURE §3 행 ag): data/runtime_v3/deskfeed/shadow_mix/{book,model,commander,on}.json — 덮어쓰기, 엔진 상태에서 다시 만들 수 있음.
주기: crypto_shadow_engines.py 가 세 엔진 실행 뒤 부른다(5분). 가상 체결만 — 주문·서명·계좌 경로 없음.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "research")); sys.path.insert(0, str(ROOT / "scripts" / "ops"))
import terdien_v2_live_data as LD  # noqa: E402
import zone_signal_study as Z  # noqa: E402

SYM = "BTC"
EQUITY0 = 10_000.0
LEV, MARGIN_FRAC, MMR = 5.0, 0.20, 0.005           # 정민님 10-29 "배율 5배 · 시드 20 %"(§36), 격리 유지증거금 근사
LIQ_DIST = 1.0 / LEV - MMR                          # 19.5 % — 손절폭이 이 이상이면 손절 전에 강제청산이라 건너뜀
PLAN_AT = "2026-10-29T15:00"                        # = crypto_breakout_v3 · crypto_zone3_sp PLAN_AT(본절 전환) · 계좌 시작
ANCHOR = "2026-05-15"
FUND_STALE_US = (8 * 3600 + 600) * 10**6
H8 = 8 * 3600 * 10**6
MIN = 60 * 10**6
STRATS = (("SP", "지지 눌림 롱", 1), ("BRK", "돌파 롱", 1), ("T20", "20일 신저가 숏", -1))
NAME = {k: v for k, v, _ in STRATS}
TAG = {"SP": "지지", "BRK": "돌파", "T20": "신저가"}   # 데스크 표의 짧은 이름(데스크 코드가 "돌파" · "지지"로 묶는다)
PASS = {"SP": dict(min_n=100, avg_r_gt=0.0, t_ge=2.0), "BRK": dict(min_n=60, avg_r_gt=0.0, t_ge=2.0), "T20": dict(min_n=20, avg_r_gt=0.0, t_ge=None)}
SPEC = "섀도우 BTC 묶음 · 지지 눌림 롱 + 돌파 롱 + 20일 신저가 숏 · 배율 5배 · 진입마다 증거금 20 % · 전략마다 1건 · 펀딩 반영"
US = lambda d: int(np.datetime64(d, "us").astype(np.int64))  # noqa: E731


def paths(root: Path) -> dict:
    rt = root / "data" / "runtime_v3"
    return dict(brk=rt / "breakout_v3" / "state.json", brk_on=rt / "breakout_v3" / "desired.json", sp=rt / "zone3_sp" / "state.json",
                sp_on=rt / "zone3_sp" / "desired.json", sp_model=rt / "deskfeed" / "zone3_sp" / "model.json", tt=rt / "turtle_short" / "state.json", tt_on=rt / "turtle_short" / "desired.json",
                feed=rt / "deskfeed" / "shadow_mix")


def read(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def write_json(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True); tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, default=float), encoding="utf-8"); os.replace(tmp, p)


# ------------------------------------------------------------------ 펀딩(레이크 + 공개 REST 캐시)
def funding() -> tuple[np.ndarray, np.ndarray]:
    """BTC 정산 펀딩비(시각 us, 비율). 레이크 = available_at(정산 + 몇 초), 캐시 = 정산 시각 — 8시간 칸으로 맞춰 겹치면 레이크 값."""
    la, lv = Z.load_series(SYM, "funding_1m", "funding_rate_e8", "funding_time")
    out = {}
    live = LD.ctx_topup(SYM).get("fund")
    if live is not None:
        for a, v in zip(*live):
            out[(int(a) + 10 * MIN) // H8] = (int(a), float(v))
    for a, v in zip(np.asarray(la, np.int64), np.asarray(lv, float)):
        out[(int(a) + 10 * MIN) // H8] = (int(a), float(v))
    ks = sorted(out)
    return np.array([out[k][0] for k in ks], np.int64), np.array([out[k][1] for k in ks])


# ------------------------------------------------------------------ 엔진 → 같은 모양
def unify(brk: dict, sp: dict, tt: dict) -> tuple[list[dict], list[dict]]:
    """BTC 체결(열림 · 청산)과 대기 주문. u = R × 손절폭 = 명목 1 당 손익(수수료 · 불타기 포함, 펀딩 전)."""
    fills, pend = [], []
    for x in brk.get("trades", []):
        if x["sym"] != SYM:
            continue
        if x["status"] == "pending":
            pend.append(dict(id=x["id"], strat="BRK", sym=SYM, side=1, kind="돌파 역지정가 매수", px=x["trigger"], cancel=x["cancel"], cancel_side="아래",
                             stop0=x["stop0"], stop_pct=(x["trigger"] - x["stop0"]) / x["trigger"], t_arm=x["t_box"], t_expire=x["t_expire"]))
            continue
        sp_ = (x["entry"] - x["stop"]) / x["entry"]
        fills.append(dict(id=x["id"], strat="BRK", sym=SYM, side=1, status=x["status"], t_fill=x["t_fill"], t_exit=x.get("t_exit"), r=x["r"],
                          entry=x["entry"], stop0=x["stop"], sl_now=x["sl_now"], mark_px=x.get("mark_px"), exit_px=x.get("exit_px"), why=x.get("why"),
                          breakeven=x["breakeven"], stop_pct=sp_, adds_px=[a[1] for a in x.get("adds") or []]))
    for x in sp.get("events", []):
        if x["sym"] != SYM:
            continue
        if x["status"] == "pending":
            pend.append(dict(id=x["id"], strat="SP", sym=SYM, side=1, kind="지지 상단 지정가 매수", px=x["limit"], cancel=x["away"], cancel_side="위",
                             stop0=x["stop0"], stop_pct=x["stop_pct"], t_arm=x["t_arm"], t_expire=x["t_expire"]))
        elif x["status"] in ("open", "closed"):
            fills.append(dict(id=x["id"], strat="SP", sym=SYM, side=1, status=x["status"], t_fill=x["t_fill"], t_exit=x.get("t_exit"), r=x["r"],
                              entry=x["entry"], stop0=x["stop0"], sl_now=x["sl_now"], mark_px=x.get("mark_px"), exit_px=x.get("exit_px"), why=x.get("why"),
                              breakeven=x["breakeven"], stop_pct=x["stop_pct"], adds_px=[]))
    for x in tt.get("trades", []):
        if x["sym"] != SYM:
            continue
        fills.append(dict(id=x["id"], strat="T20", sym=SYM, side=-1, status=x["status"], t_fill=x["t_fill"], t_exit=x.get("t_exit"), r=x["r"],
                          entry=x["entry"], stop0=x["stop"], sl_now=x["stop"], mark_px=x.get("mark_px"), exit_px=x.get("exit_px"), why=x.get("why"),
                          breakeven=False, stop_pct=x["stop_pct"], adds_px=[]))
    return fills, pend


def avg_entry(f: dict) -> float:
    """평단 — 돌파 불타기는 첫 명목의 절반씩(엔진 규칙)이라 수량 가중."""
    a = f.get("adds_px") or []
    return (1 + 0.5 * len(a)) / (1 / f["entry"] + sum(0.5 / x for x in a))


def account(fills: list[dict], start: int, now: int, fa: np.ndarray, fv: np.ndarray) -> tuple[list[dict], dict]:
    """start 뒤 체결을 시간순으로 한 계좌에. 같은 시각이면 청산 먼저(자기 진입보다는 뒤)."""
    xs = [dict(f) for f in fills if f["t_fill"] >= start]
    ev = sorted([(f["t_fill"], 1, i) for i, f in enumerate(xs)]
                + [(f["t_exit"], 0 if f["t_exit"] > f["t_fill"] else 2, i) for i, f in enumerate(xs) if f["status"] == "closed"])
    eq, peak, mdd, curve = EQUITY0, EQUITY0, 0.0, [[start // 10**6, EQUITY0]]
    held, taken = {}, []
    fsum = lambda a, b: float(np.nansum(fv[(fa > a) & (fa <= b)]))  # noqa: E731
    for t_, kind, i in ev:
        f = xs[i]
        if kind == 1:
            if f["strat"] in held.values() or f["stop_pct"] >= LIQ_DIST:
                f["skip"] = "같은 전략 보유 중" if f["strat"] in held.values() else "강제청산 거리"
                continue
            margin = min(MARGIN_FRAC * eq, eq - sum(xs[j]["margin"] for j in held))
            if margin <= 0:
                f["skip"] = "증거금 없음"
                continue
            f.update(margin=margin, notional=margin * LEV, eq_fill=eq)
            held[i] = f["strat"]
            taken.append(f)
            continue
        if i not in held:
            continue
        del held[i]
        fund = f["side"] * fsum(f["t_fill"], f["t_exit"])
        f["fund_pnl"] = -f["notional"] * fund
        f["pnl"] = f["notional"] * f["r"] * f["stop_pct"] + f["fund_pnl"]
        eq += f["pnl"]
        peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
        curve.append([f["t_exit"] // 10**6, eq])
    for i in held:
        f = xs[i]
        fund = f["side"] * fsum(f["t_fill"], now)
        f["fund_pnl"] = -f["notional"] * fund
        f["pnl_open"] = f["notional"] * f["r"] * f["stop_pct"] + f["fund_pnl"]

    def tally(rows, rule):
        cl = np.array([f["r"] for f in rows if f["status"] == "closed"])
        t_ = float(cl.mean() / cl.std(ddof=1) * np.sqrt(len(cl))) if len(cl) > 2 and cl.std() > 0 else None
        v = dict(n=len(cl), avg_r=float(cl.mean()) if len(cl) else None, t=t_, win=float((cl > 0.25).mean()) if len(cl) else None,
                 stop=float((cl <= -0.9).mean()) if len(cl) else None)
        if rule is not None:
            v["verdict"] = (f"판정 전({rule['min_n']}건 미만)" if v["n"] < rule["min_n"] else
                            ("통과" if (v["avg_r"] or 0) > rule["avg_r_gt"] and (rule["t_ge"] is None or (v["t"] or 0) >= rule["t_ge"]) else "불합격"))
        return v
    by = {k: tally([f for f in taken if f["strat"] == k], PASS[k]) for k, _, _ in STRATS}
    opn = [f for f in taken if "pnl_open" in f]
    tl = dict(tally(taken, None), equity=eq / EQUITY0, equity_usd=eq, equity0=EQUITY0, ret=eq / EQUITY0 - 1, dd_closed_basis=mdd,
              open=len(opn), open_pnl=float(sum(f["pnl_open"] for f in opn)), margin_used=float(sum(f["margin"] for f in opn)),
              verdict=" · ".join(f"{NAME[k]} {v['verdict']}" for k, v in by.items()), by={NAME[k]: v for k, v in by.items()}, curve=curve)
    return taken, tl


# ------------------------------------------------------------------ 출력
def build(root: Path = ROOT) -> dict:
    P = paths(root)
    brk, sp, tt = read(P["brk"]), read(P["sp"]), read(P["tt"])
    if brk is None or sp is None:
        raise RuntimeError(f"엔진 결과 없음: 돌파 {'있음' if brk else '없음'} · 지지 {'있음' if sp else '없음'}")
    tt = tt or dict(trades=[], last_end={})
    now = int(time.time() * 10**6)
    start = US(PLAN_AT)
    fa, fv = funding()
    f_last = int(fa[-1]) if len(fa) else 0
    stale = now - f_last > FUND_STALE_US
    fills, pend = unify(brk, sp, tt)
    live, tl = account(fills, start, now, fa, fv)
    _, rp = account(fills, US(ANCHOR), now, fa, fv)
    s = lambda us: int(us // 10**6)  # noqa: E731
    eq_now = tl["equity_usd"]
    side_kr = lambda f: "롱" if f["side"] == 1 else "숏"  # noqa: E731
    pos = [dict(id=f["id"], strat=TAG[f["strat"]], sym=SYM, side=side_kr(f), entry=f["entry"], avg=avg_entry(f), stop_now=f["sl_now"], stop0=f["stop0"],
                mark_px=f["mark_px"], t_fill=s(f["t_fill"]), margin=f["margin"] * (1 + 0.5 * len(f["adds_px"])),
                notional=f["notional"] * (1 + 0.5 * len(f["adds_px"])), lev=LEV, qty=f["notional"] * (1 + 0.5 * len(f["adds_px"])) / avg_entry(f),
                pnl=f["pnl_open"], fund_pnl=f["fund_pnl"], r=f["r"], breakeven=f["breakeven"], risk_money=f["notional"] * f["stop_pct"],
                risk_pct=100 * f["notional"] * f["stop_pct"] / eq_now, adds=len(f["adds_px"]))
           for f in live if "pnl_open" in f]
    live_ids = {f["id"] for f in live}
    replay_open = [dict(id=f["id"], strat=TAG[f["strat"]], sym=SYM, side=side_kr(f), entry=f["entry"], stop_now=f["sl_now"], stop0=f["stop0"],
                        mark_px=f["mark_px"], r=f["r"], breakeven=f["breakeven"], t_fill=s(f["t_fill"]))
                   for f in fills if f["status"] == "open" and f["id"] not in live_ids]
    hist = []
    for f in live:
        hist.append(dict(t=s(f["t_fill"]), id=f["id"], strat=TAG[f["strat"]], sym=SYM, side=side_kr(f), kind="진입", px=f["entry"],
                         qty=f["notional"] / f["entry"], notional=f["notional"], pnl=None, why=f"{NAME[f['strat']]} 체결"))
        if f["status"] == "closed" and "pnl" in f:
            hist.append(dict(t=s(f["t_exit"]), id=f["id"], strat=TAG[f["strat"]], sym=SYM, side=side_kr(f), kind="청산", px=f["exit_px"],
                             qty=f["notional"] / f["entry"], notional=f["notional"] * f["exit_px"] / f["entry"], pnl=f["pnl"], fund_pnl=f["fund_pnl"],
                             r=f["r"], why=f["why"], entry=f["entry"], avg=avg_entry(f), t_fill=s(f["t_fill"]), margin=f["margin"], eq_fill=f["eq_fill"]))
    hist.sort(key=lambda h: h["t"], reverse=True)
    pending = [dict(p, key=p["strat"], strat=TAG[p["strat"]], side=side_kr(p), t_arm=s(p["t_arm"]), t_expire=s(p["t_expire"]),
                    risk_pct=100 * MARGIN_FRAC * LEV * p["stop_pct"], skip_liq=p["stop_pct"] >= LIQ_DIST) for p in pend]
    last_end = {k: v for st in (brk, sp, tt) for k, v in (st.get("last_end") or {}).items() if k == SYM}
    fund_info = dict(last=s(f_last), stale=bool(stale))
    write_json(P["feed"] / "book.json", dict(at=s(now), started_at=s(start), equity0=EQUITY0, equity=eq_now, open_pnl=tl["open_pnl"],
                                             nav=eq_now + tl["open_pnl"], margin_used=tl["margin_used"], ret=tl["ret"], dd_closed_basis=tl["dd_closed_basis"],
                                             lev=LEV, margin_frac=MARGIN_FRAC, positions=pos, pending=pending, replay_open=replay_open, fills=hist[:2000],
                                             curve=tl["curve"], data_end={k: s(v) for k, v in last_end.items()}, funding=fund_info))
    spm = read(P["sp_model"]) or {}
    tn = (tt.get("now") or {}).get(SYM) or {}
    t20_now = dict(tn, reason=("하락장 — 20일 최저가 " + (f"{tn['low20']:,.1f}" if tn.get("low20") else "—") + " 아래 일봉 마감이면 숏") if tn.get("bear")
                   else (f"하락장 아님 — 일봉 {tn['close']:,.1f} > EMA200 {tn['ema200']:,.1f}" if tn.get("close") and tn.get("ema200") else "자료 없음"))
    model = dict(at=s(now), engine="shadow_mix", spec=SPEC, started_at=s(start), anchor=ANCHOR, plan_at=PLAN_AT,
                 now=spm.get("now", {}), t20_now=t20_now,
                 tally={k: v for k, v in tl.items() if k != "curve"}, replay={k: v for k, v in rp.items() if k != "curve"},
                 pass_rule=PASS["SP"], pass_rules={NAME[k]: v for k, v in PASS.items()}, funding=fund_info,
                 rule=dict(leverage=LEV, margin_frac=MARGIN_FRAC, stack=1, liq_dist=LIQ_DIST, sym=SYM,
                           btc_ath_min=(spm.get("rule") or {}).get("btc_ath_min"), rally30_max=(spm.get("rule") or {}).get("rally30_max"),
                           be=dict(sp="+2R → 평단 + 0.3 %", brk="+1R → 진입가 + 0.3 %", t20="없음(10일 고가 청산)")))
    write_json(P["feed"] / "model.json", model)
    write_commander(P, live, pending, tl, eq_now, now, start, fund_info)
    on = any((read(P[k]) or {}).get("on", k != "sp_on") for k in ("brk_on", "sp_on", "tt_on"))
    if on:
        write_json(P["feed"] / "on.json", dict(on=True, at=s(now)))
    else:
        (P["feed"] / "on.json").unlink(missing_ok=True)
    return dict(live=len(live), open=len(pos), pending=len(pending), replay_open=len(replay_open), tally=tl["by"], equity=eq_now, funding_stale=stale)


def write_commander(P, live, pending, tl, eq_now, now, start, fund_info):
    """커맨더센터 표(정민님 10-29 — %마다 기준: 평단 = 평단 대비 가격 % · 5배 = 그 × 배율 · 계좌 = 금액 ÷ 계좌, 금액은 수수료 · 펀딩 포함)."""
    money = lambda v: f"{'-' if v < 0 else '+'}${abs(v):,.0f}"  # noqa: E731
    px_ = lambda v: f"{v:,.6g}"  # noqa: E731
    lev = f"{LEV:.0f}배"
    s = lambda us: int(us // 10**6)  # noqa: E731
    nav = eq_now + tl["open_pnl"]
    cl = [f for f in live if f["status"] == "closed" and "pnl" in f]
    n, win = len(cl), sum(f["pnl"] > 0 for f in cl)
    last = max(cl, key=lambda f: f["t_exit"], default=None)

    def pc(x, a, side):  # 방향 반영 평단 대비 %
        return side * 100 * (x - a) / a
    pairs = [(("평가금", f"${nav:,.0f} · 시작 대비 {100 * (nav / EQUITY0 - 1):+.1f}%"), ("보유", f"{tl['open']}건")),
             (("평가 손익", f"{money(tl['open_pnl'])} · 계좌 {100 * tl['open_pnl'] / eq_now:+.1f}%"), ("대기 주문", f"{len(pending)}건")),
             (("확정 손익", f"{money(eq_now - EQUITY0)} · 시작 대비 {100 * (eq_now / EQUITY0 - 1):+.1f}%"), ("청산", f"{n}건")),
             (("최대 낙폭", f"계좌 -{100 * tl['dd_closed_basis']:.1f}%"), ("이익 청산", f"{100 * win / n:.0f}%" if n else "—")),
             (("시작", time.strftime("%m-%d %H:%M", time.localtime(s(start)))),
              ("최근 청산", f"{NAME[last['strat']]} {last['why']} · 계좌 {100 * last['pnl'] / last['eq_fill']:+.1f}%" if last else "—")),
             (("크기", f"{lev} · 증거금 {100 * MARGIN_FRAC:.0f}%"),
              ("펀딩", ("늦음 · " if fund_info["stale"] else "") + time.strftime("%m-%d %H:%M", time.localtime(fund_info["last"]))))]
    summary = [dict(k1=l[0], v1=l[1], k2=r[0], v2=r[1]) for l, r in pairs]
    rows = []
    for k, nm, side in STRATS:
        opn = [f for f in live if f["strat"] == k and "pnl_open" in f]
        pe = [p for p in pending if p["key"] == k]
        legs = []
        for f in opn:
            a = avg_entry(f)
            at_stop = f["notional"] * (1 + 0.5 * len(f["adds_px"])) * side * (f["sl_now"] - a) / a - f["notional"] * 0.002
            legs.append((a, f["sl_now"], at_stop, f["pnl_open"], f["mark_px"]))
        for p in pe:
            notl = MARGIN_FRAC * LEV * eq_now
            legs.append((p["px"], p["stop0"], -notl * (p["stop_pct"] + 0.002), None, None))
        j = lambda xs: " / ".join(xs) or "—"  # noqa: E731
        rows.append(dict(sym=f"BTC {nm}",
                         px=j([px_(lg[0]) + (" 대기" if lg[3] is None else "") for lg in legs]),
                         pnl=j([f"평단 {pc(mk, a, side):+.2f}% · {lev} {LEV * pc(mk, a, side):+.1f}% · {money(v)}" if v is not None else "대기"
                                for a, _, _, v, mk in legs]),
                         stop=j([f"{px_(st)} · 평단 {pc(st, a, side):+.2f}%" for a, st, *_ in legs]),
                         at_stop=j([f"{lev} {LEV * pc(st, a, side):+.1f}% · {money(v)} · 계좌 {100 * v / eq_now:+.1f}%" for a, st, v, *_ in legs])))
    write_json(P["feed"] / "commander.json", dict(at=s(now), summary=summary, symbols=rows))


if __name__ == "__main__":
    o = build(Path(sys.argv[sys.argv.index("--root") + 1]) if "--root" in sys.argv else ROOT)
    print(f"{time.strftime('%m-%d %H:%M')} BTC 묶음 계좌 ${o['equity']:,.0f} · 계좌 체결 {o['live']} · 열림 {o['open']} · 대기 {o['pending']} · "
          f"재생 열림 {o['replay_open']}{' · 펀딩 늦음' if o['funding_stale'] else ''}", flush=True)
