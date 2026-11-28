"""TERDIEN V3 돌파 추세 섀도우 엔진(2026-10-26, 정민님 "최대한으로 가자 · 섀도우 및 차트 표시 둘 다 반영").

무엇: 메이저 4종(BTC·ETH·SOL·XRP) 4H 마감마다 직전 12봉 상자 위 + 0.1 ATR4H 에 역지정 롱을 3일 걸어 두고(그 전에 상자 아래
  − 0.1 ATR4H 를 먼저 깨면 취소), 체결되면 손절 = 상자 중간 · 고정 익절 없음 · +1R 에 본절(PLAN_AT 뒤 체결 = 진입가 + 0.3 %) · 확정 4H 스윙 저점 − 0.1 ATR4H 추적
  (올리기만) · 본절 뒤 스윙 저점이 높아질 때마다 0.5배 불타기 2회 · 최대 30일. 가상 체결만 — 주문·포지션·섀도우 원장 효과 없음.
  근거 = pipeline/results/session_20261026_entry_design_reset.md §29~§37(29~42차 · 명세 v2 §35 · 크기 §37).
크기: 1R = 계좌 4 %, 진입 상자 마감 때 BTC T1 하락이면 2 %(§36 42차 ×0.5). 2026-10-29 00:30 UTC 전에 마감한 상자는 2 %·1 %
  (§37 실효 상한 → 정민님 10-29 "안전 존나 따지네" · zone3 세션 §28 수익 기준 4기간 복리 최대 = 4 %).
계산: 연구 함수 그대로(scenario_lab: _bars_ohlc · _wilder · minute_context · trend_states_from · arm_breakout) + 같은 규칙의
  분 단위 추적(walk_live — exit_long_pyr 와 같은 판정에 열린 상태·손절선 경로·불타기 지점을 더해 돌려준다).
  매 실행 평가 시작(ANCHOR)부터 결정적으로 다시 계산하고, 직전 상태와 비교해 새 사건만 원장에 붙인다(상태가 원장과 어긋날 수 없음).
  레이크 뒤 최근분은 terdien_v2_live_data 공개 REST 캐시(같은 캐시 공유).
저장(소유 = 이 스크립트):
  data/runtime_v3/breakout_v3/ledger.jsonl — 진입·청산·대기·수정 사건 추가 전용(수정·삭제 없음) · 상한 50MB(넘으면 쓰지 않고 오류)
  data/runtime_v3/breakout_v3/state.json  — 마지막 계산 결과(거래 목록 · 엔진 시작 시각, 덮어쓰기 · 원장과 데이터로 다시 만들 수 있음)
  data/runtime_v3/deskfeed/breakout_v3/<SYM>.json · model.json — 데스크 차트 표식(돌파 상자 · 진입 · 손절·추적선 경로 · 불타기 · 청산)과 성적(덮어쓰기)
주기: crypto_desk_feed.run_side_feeds 가 5분마다 분리 실행(--once). 잠금 파일로 한 번에 하나.
사용: python/.venv/Scripts/python.exe scripts/ops/crypto_breakout_v3.py --once [--status] [--root <격리 폴더>]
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

SYMS = ("BTC", "ETH", "SOL", "XRP")
ANCHOR = "2026-05-15"                 # 평가 시작 = VAL-V3-01 잠금(2025-10-01~2026-05-14) 뒤. 예열은 읽기만(잠금 규칙 eval)
WARMUP_DAYS = 130                     # BTC T1(일봉 EMA50 · 4H EMA50) 예열
BOX_N, TRIG_ATR, ARM_DAYS = 12, 0.1, 3          # §32 38차(즉시 · 상자 12)
ADD_W, MAX_ADD, HOLD_DAYS = 0.5, 2, 30          # §33 40차 P1 · §31 X1
COST_LOSS, COST_WIN = 0.002, 0.0012             # 역지정 진입 + 손절 왕복 0.2 % · 추적/만료 청산 0.12 %(연구와 같음)
RISK, RISK_BTC_DOWN = 0.02, 0.01                # §37 정민님 "최대한" · §36 BTC 하락 ×0.5 — SIZE_UP_AT 전에 마감한 상자
RISK_UP, RISK_UP_BTC_DOWN = 0.04, 0.02          # 정민님 10-29 4 % 선택(zone3 세션 §28: 수익 기준 4기간 복리 최대) — SIZE_UP_AT 뒤 상자
SIZE_UP_AT = "2026-10-29T00:30"                 # UTC. 이미 든 거래·과거 재계산 크기는 그대로(원장과 어긋나지 않게)
PLAN_AT, BE_OFF_NEW = "2026-10-29T15:00", 0.003  # UTC = 10-30 00:00 KST. 이 시각 뒤 체결 = 본절 진입가 + 0.3 %(정민님 10-29 BTC 묶음, 세션 §41) — 그 전 거래는 그대로
PASS_RULE = dict(min_n=60, avg_r_gt=0.0, t_ge=2.0, dd_lt=0.60)
LEDGER_CAP = 50 * 10**6
H4, MIN, DAY = 240 * 60 * 10**6, 60 * 10**6, 86400 * 10**6
SPEC = "TERDIEN V3 · 4H 12봉 돌파 롱 · 상자 중간 손절 · 1R 본절 · 4H 스윙 추적 · 불타기 0.5×2"


def paths(root: Path):
    work, feed = root / "data" / "runtime_v3" / "breakout_v3", root / "data" / "runtime_v3" / "deskfeed" / "breakout_v3"
    return dict(work=work, ledger=work / "ledger.jsonl", state=work / "state.json", lock=work / "engine.lock", feed=feed,
                desired=work / "desired.json", on=feed / "on.json", cmd=feed / "commander.json")


def is_on(P) -> bool:
    """운영 의사(커맨더 켜기·끄기). 파일이 없으면 켜짐 — 2026-10-26 정민님 승인으로 가동 중인 기본값."""
    return not P["desired"].exists() or bool(json.loads(P["desired"].read_text(encoding="utf-8")).get("on", True))


def set_on(P, on: bool, reason: str):
    """켜기·끄기 = 의사 파일 + 커맨더 탐침(on.json: 있으면 켜짐). 끈 동안 실행은 계산·원장 기록을 건너뛴다."""
    write_json(P["desired"], dict(on=on, at=int(time.time()), reason=reason))
    if on:
        write_json(P["on"], dict(on=True, at=int(time.time()), note="다음 데스크 피드 실행(5분 안)부터 계산"))
    else:
        P["on"].unlink(missing_ok=True)
    print(f"돌파 섀도우 엔진 {'켜짐' if on else '꺼짐'} — {reason}")


# ------------------------------------------------------------------ 분 단위 추적(연구 exit_long_pyr 와 같은 판정 + 열린 상태·경로)
@njit(cache=True)
def walk_live(mh, ml, mc, k, e, stop, end, hold, sw4, at4, add_w, max_add, c_loss, c_win, be_off):
    """k = 체결 분(그 분은 손절만 확인). 반환 (상태 1 손절·추적 청산 · 2 만료 · 0 열림, R, 마지막 인덱스, 지금 손절선,
    본절 여부, 불타기 수, 불타기 인덱스[2], 불타기 가격[2], 경로 인덱스[], 경로 손절선[], 경로 길이). 본절 손절 = 진입가 × (1 + be_off)."""
    risk = e - stop; rr = risk / e
    pi = np.zeros(512, np.int64); pv = np.zeros(512); n_p = 1; pi[0] = k; pv[0] = stop
    ai = np.zeros(2, np.int64); ap = np.zeros(2)
    if ml[k] <= stop:
        return 1, (-rr - c_loss) / rr, k, stop, False, 0, ai, ap, pi, pv, n_p
    lim = min(k + hold, end)
    sl = stop; hit1 = False; n_add = 0; ref = sw4[k]
    for q in range(k + 1, lim):
        if ml[q] <= sl:
            g = (sl - e) / e - (c_loss if sl < e else c_win)
            for z in range(n_add):
                g += add_w * ((sl - ap[z]) / ap[z] - 0.002)
            return 1, g / rr, q, sl, hit1, n_add, ai, ap, pi, pv, n_p
        if not hit1 and mh[q] >= e + risk:
            hit1 = True
            bp = e * (1.0 + be_off)
            if bp > sl:
                sl = bp
                if n_p < 512:
                    pi[n_p] = q; pv[n_p] = sl; n_p += 1
        if hit1:
            ns = sw4[q] - 0.1 * at4[q]
            if ns > sl and ns < mc[q]:
                sl = ns
                if n_p < 512:
                    pi[n_p] = q; pv[n_p] = sl; n_p += 1
            if n_add < max_add and sw4[q] > ref and sw4[q] > e:
                ref = sw4[q]; ai[n_add] = q; ap[n_add] = mc[q]; n_add += 1
    x = mc[lim - 1]; g = (x - e) / e - c_win
    for z in range(n_add):
        g += add_w * ((x - ap[z]) / ap[z] - 0.002)
    st = 2 if lim == k + hold else 0
    return st, g / rr, lim - 1, sl, hit1, n_add, ai, ap, pi, pv, n_p


# ------------------------------------------------------------------ 자료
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


def load_m1(sym, now):
    E.LIVE_TOPUP = LD.bars_topup
    E.START, E.END, E.WARMUP_DAYS = ANCHOR, str(np.datetime64(now + DAY, "us"))[:10], WARMUP_DAYS
    m = E.load_1m(sym)
    return m.filter(pl.col("t") < now // MIN * MIN)  # 진행 중인 1분봉 제외


def btc_regime(now):
    m = load_m1("BTC", now)
    keep = (E.START, E.END, E.WARMUP_DAYS)
    try:
        return L.trend_states_from(m)[L.TR_NAMES[0]]
    finally:
        E.START, E.END, E.WARMUP_DAYS = keep


# ------------------------------------------------------------------ 결정적 재계산
def risk_for(t_box: int, reg: int) -> float:
    """상자 마감 시각·BTC 국면 → 1R(계좌 비율). 크기를 올린 시각 뒤 상자만 새 크기."""
    up = t_box >= L.US(SIZE_UP_AT)
    return (RISK_UP_BTC_DOWN if reg == -1 else RISK_UP) if up else (RISK_BTC_DOWN if reg == -1 else RISK)


def compute(sym, m1, t1, now):
    """평가 시작부터 지금까지 이 종목의 거래·대기 주문 전부(연구 sim42 B 와 같은 직렬화)."""
    mt = m1["t"].to_numpy(); mh, ml, mc = (m1[x].to_numpy() for x in ("h", "l", "c"))
    n = len(mt); last_end = int(mt[-1]) + MIN  # 마지막 확정 1분봉의 끝
    cx = L.minute_context(m1)
    ct, o4, h4, l4, c4 = L._bars_ohlc(m1, 240)
    done = ct <= last_end                         # 마감된 4H 봉만
    pc = np.concatenate([[c4[0]], c4[:-1]])
    atr = L._wilder(np.maximum(h4 - l4, np.maximum(abs(h4 - pc), abs(l4 - pc))), 14)
    hh = pl.Series(h4).rolling_max(BOX_N).to_numpy(); ll = pl.Series(l4).rolling_min(BOX_N).to_numpy()
    t0 = L.US(ANCHOR)
    out, busy = [], 0
    for i in range(BOX_N + 1, len(ct)):
        if not done[i] or ct[i] < t0 or not (atr[i] > 0) or ct[i] < busy:
            continue
        a4 = float(atr[i]); j = int(np.searchsorted(mt, ct[i]))
        if j >= n:
            continue
        H, Lo = float(hh[i]), float(ll[i]); up, dn = H + TRIG_ATR * a4, Lo - TRIG_ATR * a4
        arm_full = j + ARM_DAYS * 1440
        k, stt = L.arm_breakout(mh, ml, j, up, dn, min(arm_full, n))
        reg = L.state_at(t1, int(ct[i]))
        base = dict(id=f"BRK-{sym}-{int(ct[i])}", sym=sym, t_box=int(ct[i]), box=dict(t0=int(ct[i - BOX_N]) - H4, t1=int(ct[i]), hi=H, lo=Lo),
                    atr=a4, trigger=up, cancel=dn, stop0=(H + Lo) / 2, btc_t1=reg, risk=risk_for(int(ct[i]), reg))
        if stt == 0:
            if arm_full > n:   # 3일이 아직 안 지남 = 대기 중 주문
                out.append(dict(base, status="pending", t_expire=int(ct[i]) + ARM_DAYS * DAY))
                break
            busy = int(mt[k]) + MIN
            continue
        if stt != 1:          # 아래가 먼저 깨짐(또는 같은 분 양쪽) = 취소
            busy = int(mt[k]) + MIN
            continue
        stop = (H + Lo) / 2
        if up <= stop:
            busy = int(mt[k]) + MIN
            continue
        be_off = BE_OFF_NEW if int(mt[k]) >= L.US(PLAN_AT) else 0.0   # 체결 시각으로 나눔 — 전환 전 거래는 그대로
        st, r, xi, sl_now, be, n_add, ai, ap, pi, pv, n_p = walk_live(mh, ml, mc, k, up, stop, n, HOLD_DAYS * 1440, cx["sw4"], cx["at4"],
                                                                       ADD_W, MAX_ADD, COST_LOSS, COST_WIN, be_off)
        tr = dict(base, t_fill=int(mt[k]), entry=up, stop=stop, r=float(r), sl_now=float(sl_now), breakeven=bool(be),
                  adds=[[int(mt[ai[z]]), float(ap[z])] for z in range(n_add)],
                  path=[[int(mt[pi[z]]), float(pv[z])] for z in range(n_p)])
        if st == 0:
            tr.update(status="open", mark_px=float(mc[xi]), t_mark=int(mt[xi]) + MIN)
            out.append(tr)
            break
        x_px = float(sl_now) if st == 1 else float(mc[xi])
        why = "만료" if st == 2 else ("손절" if not be else ("본절" if abs(x_px - up * (1.0 + be_off)) / up < 1e-9 else "추적 청산"))
        tr.update(status="closed", t_exit=int(mt[xi]) + MIN, exit_px=x_px, why=why)
        out.append(tr)
        busy = int(mt[xi]) + MIN
    return out, last_end


# ------------------------------------------------------------------ 성적
def tally(trades, started):
    cl = sorted([x for x in trades if x["status"] == "closed" and x["t_fill"] >= started], key=lambda x: x["t_exit"])
    r = np.array([x["r"] for x in cl]) if cl else np.array([])
    eq = [1.0]
    for x in cl:
        eq.append(eq[-1] * (1 + x["risk"] * x["r"]))
    eq = np.array(eq); dd = float((1 - eq / np.maximum.accumulate(eq)).max())
    t = float(r.mean() / r.std(ddof=1) * np.sqrt(len(r))) if len(r) > 2 and r.std() > 0 else None
    op = [x for x in trades if x["status"] == "open"]
    p = PASS_RULE
    verdict = (f"판정 전({p['min_n']}건 미만)" if len(r) < p["min_n"] else
               ("통과" if r.mean() > p["avg_r_gt"] and (t or 0) >= p["t_ge"] and dd < p["dd_lt"] else "불합격"))
    return dict(n=len(r), avg_r=float(r.mean()) if len(r) else None, t=t, win=float((r > 0).mean()) if len(r) else None,
                equity=float(eq[-1]), dd_closed_basis=dd, open=len(op), open_mtm_risk=float(sum(x["risk"] * x["r"] for x in op)), verdict=verdict)


# ------------------------------------------------------------------ 원장·데스크
def append(P, ev):
    if P["ledger"].exists() and P["ledger"].stat().st_size > LEDGER_CAP:
        raise RuntimeError(f"원장 {P['ledger'].stat().st_size / 1e6:.0f}MB > 상한")
    with open(P["ledger"], "a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False, default=float) + "\n")


def write_json(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True); tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, default=float), encoding="utf-8"); os.replace(tmp, p)


def diff_events(prev, cur, now, started):
    """직전 계산과 비교한 새 사건(엔진 시작 뒤 체결분만 판정 표본)."""
    pv = {x["id"]: x for x in prev}; ev = []
    for x in cur:
        o = pv.get(x["id"]); live = x.get("t_fill", x["t_box"]) >= started
        slim = {k: x.get(k) for k in ("id", "sym", "t_box", "trigger", "cancel", "stop0", "atr", "btc_t1", "risk", "box")}
        if x["status"] == "pending" and (o is None or o["status"] != "pending"):
            ev.append(dict(kind="pending", at=now, live=live, **slim, t_expire=x["t_expire"]))
        if x["status"] in ("open", "closed") and (o is None or o["status"] == "pending"):
            ev.append(dict(kind="open", at=now, live=live, **slim, t_fill=x["t_fill"], entry=x["entry"], stop=x["stop"]))
        if x["status"] == "closed" and (o is None or o["status"] != "closed"):
            ev.append(dict(kind="close", at=now, live=live, id=x["id"], sym=x["sym"], t_exit=x["t_exit"], exit_px=x["exit_px"], why=x["why"],
                           r=x["r"], adds=x["adds"], risk=x["risk"]))
        elif x["status"] == "closed" and o is not None and o["status"] == "closed" and abs(o["r"] - x["r"]) > 1e-6:
            ev.append(dict(kind="revise", at=now, id=x["id"], r_before=o["r"], r_after=x["r"], note="자료 보정으로 결과가 바뀜"))
    cur_ids = {x["id"] for x in cur}
    for o in prev:
        if o["id"] not in cur_ids and o["status"] in ("open", "closed"):
            ev.append(dict(kind="revise", at=now, id=o["id"], note="재계산에서 사라짐(자료 보정)", before=o["status"]))
    return ev


def desk_mark(x, started):
    """데스크 차트 표식 한 개(시각 = 초). 기존 TERDIEN 문서 모양 + box · path · adds · trail."""
    s = lambda us: int(us // 10**6)  # noqa: E731
    replay = x["status"] != "pending" and x.get("t_fill", x["t_box"]) < started  # 대기 주문은 지금 살아 있는 주문
    st = {"pending": "대기", "open": "진행 중"}.get(x["status"], x.get("why") or "끝남")
    # 화살표 시각 t = 체결 분(대기 주문은 상자 마감)
    m = dict(sig="BRK", group="BRK", name="돌파", long=True, t=s(x.get("t_fill", x["t_box"])), grade="재생" if replay else "고정", z=None, B=None,
             status=st, replay=replay, taken=x["status"] != "pending", size=100 * x["risk"], btc_t1=x["btc_t1"],
             box=dict(t0=s(x["box"]["t0"]), t1=s(x["box"]["t1"]), hi=x["box"]["hi"], lo=x["box"]["lo"]),
             entry=x.get("entry", x["trigger"]), stop=x.get("stop", x["stop0"]), target=None, r=x.get("r") if x["status"] == "closed" else None,
             mtm_r=x.get("r") if x["status"] == "open" else None)
    if x["status"] == "pending":
        m.update(trigger=x["trigger"], cancel=x["cancel"], expire_t=s(x["t_expire"]))
        return m
    R = x["entry"] - x["stop"]
    m.update(fill_t=s(x["t_fill"]), exit_t=s(x["t_exit"]) if x.get("t_exit") else None, exit_px=x.get("exit_px"),
             path=[[s(t), v] for t, v in x["path"]], adds=[[s(t), v] for t, v in x["adds"]],
             trail=dict(kind="swing4h", arm=x["entry"] + R, now=x["sl_now"] if x["status"] == "open" else None, be=x["breakeven"]))
    return m


def write_desk(P, trades, started, last_end, tl):
    for sym in SYMS:
        ms = sorted([desk_mark(x, started) for x in trades if x["sym"] == sym], key=lambda m: m["t"])
        write_json(P["feed"] / f"{sym}.json", dict(at=int(time.time()), data_end=last_end.get(sym, 0) // 10**6, line=[], marks=ms, sources={}))
    write_json(P["feed"] / "model.json", dict(at=int(time.time()), spec=SPEC, engine="breakout_v3", started_at=started // 10**6,
                                               anchor=ANCHOR, tally=tl, pass_rule=PASS_RULE,
                                               rule=dict(box_n=BOX_N, trig_atr=TRIG_ATR, arm_days=ARM_DAYS, add_w=ADD_W, max_add=MAX_ADD,
                                                         hold_days=HOLD_DAYS, risk=RISK_UP, risk_btc_down=RISK_UP_BTC_DOWN,
                                                         risk_before=RISK, risk_btc_down_before=RISK_BTC_DOWN, size_up_at=SIZE_UP_AT)))


def write_commander(P, trades, tl, now):
    """커맨더센터 표 2개(성적 · 종목별 지금) — 값은 사람이 읽는 문자열로 미리 만든다."""
    f = lambda v, fmt: "—" if v is None else fmt.format(v)  # noqa: E731
    kst = lambda us: time.strftime("%m-%d %H:%M", time.localtime(us / 10**6))  # noqa: E731
    summary = [dict(k="판정", v=tl["verdict"]), dict(k="엔진 시작 뒤 청산", v=f"{tl['n']}건 (판정 {PASS_RULE['min_n']}건)"),
               dict(k="평균 R · t", v=f"{f(tl['avg_r'], '{:+.2f}R')} · {f(tl['t'], '{:.2f}')}"), dict(k="승률", v=f(tl["win"], "{:.0%}")),
               dict(k="자본 배수 (청산 기준)", v=f"×{tl['equity']:.3f} · 낙폭 {tl['dd_closed_basis']:.0%}"),
               dict(k="열린 거래 평가", v=f"{tl['open']}개 · {100 * tl['open_mtm_risk']:+.2f}%"),
               dict(k="크기", v=f"1R = {100 * RISK_UP:.0f}% (BTC 하락 국면 {100 * RISK_UP_BTC_DOWN:.0f}%)")]
    rows = []
    for sym in SYMS:
        mine = [x for x in trades if x["sym"] == sym]
        cur = next((x for x in mine if x["status"] in ("open", "pending")), None)
        last = max((x for x in mine if x["status"] == "closed"), key=lambda x: x["t_exit"], default=None)
        if cur is None:
            row = dict(sym=sym, state="없음", px="—", stop="—", risk="—")
        elif cur["status"] == "pending":
            row = dict(sym=sym, state=f"돌파 대기 ~{kst(cur['t_expire'])}", px=f"{cur['trigger']:.6g} 넘으면", stop=f"{cur['stop0']:.6g}",
                       risk=f"{100 * cur['risk']:.0f}%")
        else:
            row = dict(sym=sym, state=f"진행 중 {cur['r']:+.2f}R", px=f"{cur['entry']:.6g}", stop=f"{cur['sl_now']:.6g}", risk=f"{100 * cur['risk']:.0f}%")
        row["last"] = "—" if last is None else f"{kst(last['t_exit'])} {last['why']} {last['r']:+.2f}R"
        rows.append(row)
    write_json(P["cmd"], dict(at=now // 10**6, summary=summary, symbols=rows))
    if is_on(P):  # 실행 도중 꺼졌으면 탐침을 되살리지 않는다
        write_json(P["on"], dict(on=True, at=now // 10**6))


# ------------------------------------------------------------------ 실행
def run(P, refresh=True):
    P["work"].mkdir(parents=True, exist_ok=True)
    prev = json.loads(P["state"].read_text(encoding="utf-8")) if P["state"].exists() else dict(trades=[], started_at=None)
    now = int(time.time() * 10**6)
    status = LD.refresh(list(SYMS), lake_last(SYMS)) if refresh else {}
    t1 = btc_regime(now)
    trades, last_end = [], {}
    for sym in SYMS:
        m1 = load_m1(sym, now)
        if m1.height < 1440:
            continue
        tr, le = compute(sym, m1, t1, now)
        trades += tr; last_end[sym] = le
    started = prev["started_at"] or now
    ev = diff_events(prev["trades"], trades, now, started)
    for e_ in ev:
        append(P, e_)
    tl = tally(trades, started)
    write_json(P["state"], dict(at=now, started_at=started, spec=SPEC, trades=trades, last_end=last_end,
                                refresh={k: v for k, v in status.items() if v != "ok"}))
    write_desk(P, trades, started, last_end, tl)
    write_commander(P, trades, tl, now)
    print(f"{time.strftime('%m-%d %H:%M')} 거래 {len(trades)} · 새 사건 {len(ev)} · 열림 {tl['open']} · 엔진 시작 뒤 청산 {tl['n']} · "
          f"자료 끝 {min(last_end.values()) // 10**6 if last_end else 0}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true"); ap.add_argument("--status", action="store_true")
    ap.add_argument("--root", default=str(ROOT), help="저장 루트(격리 시험용 — 기본 = 저장소)")
    ap.add_argument("--no-refresh", action="store_true", help="REST 보충 없이 캐시만(시험용)")
    ap.add_argument("--enable", action="store_true", help="켜기(커맨더센터)"); ap.add_argument("--disable", action="store_true", help="끄기(커맨더센터)")
    ap.add_argument("--reason", default="수동")
    a = ap.parse_args(); P = paths(Path(a.root))
    if a.enable or a.disable:
        set_on(P, bool(a.enable), a.reason); return 0
    if a.status:
        print(json.dumps(json.loads((P["feed"] / "model.json").read_text(encoding="utf-8"))["tally"], ensure_ascii=False, indent=1)); return 0
    P["work"].mkdir(parents=True, exist_ok=True)
    if not is_on(P):
        P["on"].unlink(missing_ok=True)
        print(f"{time.strftime('%m-%d %H:%M')} 꺼짐(커맨더) — 건너뜀", flush=True); return 0
    try:
        fd = os.open(P["lock"], os.O_CREAT | os.O_EXCL)
    except FileExistsError:
        if time.time() - P["lock"].stat().st_mtime < 30 * 60:
            print("다른 실행 중 — 건너뜀"); return 0
        P["lock"].unlink(); fd = os.open(P["lock"], os.O_CREAT | os.O_EXCL)  # 30분 넘은 잠금 = 죽은 실행
    try:
        run(P, refresh=not a.no_refresh)
        return 0
    finally:
        os.close(fd); P["lock"].unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
