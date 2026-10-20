"""데스크 지평별 예측(2026-10-21 정민님 "수집되는 모든 데이터 빠짐없이 가중치 부여 … 단기·중기·장기 추세 예측, 변동성 예고는 방향·크기까지").

무엇: 심볼마다 단기(4시간)·중기(24시간)·장기(7일) 지평에 대해
  ① 방향 — 수집되는 신호 전부를 정규화(z, −2~+2)하고 지평별 사전 가중치(config/v3/desk_forecast_priors.json,
     문헌·실무 근거, 과거 데이터로 맞추지 않음)를 곱해 합친 점수 → 오를 확률 p_up,
  ② 변동성 — HAR-RV(1시간봉 실현 분산의 일·주·월 성분) 예상 폭 ±%, BTC는 옵션 내재변동성(DVOL)과 섞고,
     지평 안 매크로 발표·감마 반전 아래면 가산 → 1σ 범위 · 확대/보통/축소, 확대 쪽 방향(쏠림·청산 비대칭·스큐·고래).
  ③ 적중 기록 — 예측을 data/runtime_v3/forecast/<YYYY-MM>.jsonl(저장 행 ac)에 남기고 지평이 끝나면 마감 봉으로 채점
     (방향 적중률 · Brier · 1σ 범위 적중률). 지평별 30건 전에는 '검증 전'.
왜 이렇게: 10-12 예측력 조사(pipeline/results/session_20261012_signal_predictiveness.md §7)에서 개별 신호 IC가 ≈0이거나
  부호 반대였다. 그래서 가중치는 사전값으로만 두고 판정은 섀도우 적중 기록으로 한다(정민님 원칙: 사전 가중치 = 문헌값,
  판정 = 섀도우, 백테스트 튜닝 금지). 엔진 매매에는 쓰지 않는다(데스크 표시 전용).
출력: data/runtime_v3/deskfeed/forecast/<SYM>.json (저장 행 z). 표준 라이브러리만 쓴다(잡 venv 무관).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FEED = ROOT / "data" / "runtime_v3" / "deskfeed"
OUT = FEED / "forecast"
LEDGER = ROOT / "data" / "runtime_v3" / "forecast"
PRIORS = ROOT / "config" / "v3" / "desk_forecast_priors.json"
SURFACE = "http://127.0.0.1:9113"
SYMS = ["BTC", "ETH", "SOL", "XRP", "BNB"]
HZ = {"short": 4, "mid": 24, "long": 168}  # 지평(시간)
MIN_SCORED = 30  # 이 수 전에는 '검증 전'
LEDGER_KEEP_MONTHS = 6  # 저장 행 ac: 월별 파일 6개


# ── 공통 ──
def read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — 없는 피드는 그 신호만 빠진다
        return None


def write_atomic(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, p)


def clamp(v: float, lo: float = -2.0, hi: float = 2.0) -> float:
    return max(lo, min(hi, v))


def zscore(x: float, xs: list[float]) -> float | None:
    xs = [v for v in xs if v is not None and math.isfinite(v)]
    if len(xs) < 20 or x is None:
        return None
    m = sum(xs) / len(xs)
    sd = math.sqrt(sum((v - m) ** 2 for v in xs) / (len(xs) - 1))
    return None if sd <= 0 else clamp((x - m) / sd)


def rm_rows(axis: str) -> list[dict]:
    """엔진 readmodel 축(데스크 서버 경유, 읽기 전용). 실패하면 빈 목록."""
    rows: list[dict] = []
    gen = None
    try:
        for page in range(60):
            q = f"{SURFACE}/api/v1/rm/{axis}?page={page}&size=200" + (f"&gen={gen}" if gen else "")
            with urllib.request.urlopen(q, timeout=10) as r:
                d = json.loads(r.read().decode("utf-8"))
            gen = gen or d.get("gen")
            rows += d.get("rows", [])
            if len(rows) >= d.get("total", 0):
                break
    except Exception:  # noqa: BLE001
        return []
    return rows


def closed(bars: list, dur: int, now: float) -> list:
    """마감한 봉만(형성 중인 봉 제외 — 10-12 §8-4)."""
    return [b for b in bars if b[0] + dur <= now]


def ret(bars: list, n: int) -> float | None:
    if len(bars) <= n:
        return None
    a, b = bars[-1 - n][4], bars[-1][4]
    return None if not a else b / a - 1


def ema(vals: list[float], n: int) -> float | None:
    if len(vals) < 3 * n:
        return None
    w = vals[-3 * n:]
    e = sum(w[:n]) / n
    k = 2 / (n + 1)
    for v in w[n:]:
        e = v * k + e * (1 - k)
    return e


# ── 신호(심볼별). 반환 = {key: (z, 값 글, 메모)} — z는 '오를 쪽 +'로 맞춘 −2~+2. 근거가 없는 지평은 가중치 0으로 꺼진다. ──
def signals(sym: str, s: dict, m: dict, extra: dict, now: float) -> dict:
    out: dict[str, tuple[float, str, str]] = {}
    h1 = closed(s.get("h1") or [], 3600, now)
    h4 = closed(s.get("h4") or [], 14400, now)
    d1 = closed(s.get("d1long") or [], 86400, now)
    m1 = closed(s.get("m1") or [], 60, now)
    px = m1[-1][4] if m1 else (h1[-1][4] if h1 else None)

    # 엔진 추세 사실(readmodel TREND) — 판단 태그와 같은 원천
    dirz = {"Up": 1, "Down": -1}
    ko = {"Up": "상승", "Down": "하락", "Range": "박스", "Transition": "전환", "Unknown": "미확인", "Neutral": "중립", "Healthy": "건강", "Weakening": "약화", "Broken": "깨짐"}
    for tf, key in (("H1", "eng_h1"), ("H4", "eng_h4")):
        t = extra["trend"].get((sym, tf))
        if t and t.get("status") in ("READY", "STALE") and t.get("direction") in dirz:
            z = dirz[t["direction"]] * (2 if t.get("health") == "Healthy" else 1)
            out[key] = (z, f"{ko.get(t['direction'], t['direction'])}·{ko.get(t.get('health'), t.get('health'))}", "엔진 추세 사실")
        elif t:
            out[key] = (0.0, ko.get(t.get("direction"), str(t.get("direction") or t.get("status"))), "엔진 추세 사실(방향 없음)")
    mb = extra["bias"].get(sym)
    if mb in ("Up", "Down", "Neutral"):
        out["map_bias"] = ({"Up": 2, "Down": -2, "Neutral": 0}[mb], ko[mb], "일봉→주봉 지도 편향")

    # 가격 모멘텀·반전(변동성으로 나눈 크기)
    if len(h1) > 200:
        rs = [h1[i][4] / h1[i - 1][4] - 1 for i in range(len(h1) - 720, len(h1)) if i > 0]
        sd_h = math.sqrt(sum(r * r for r in rs) / len(rs)) if rs else None
        r4 = ret(h1, 4)
        if sd_h and r4 is not None:
            out["rev_4h"] = (clamp(r4 / (sd_h * 2)), f"{r4 * 100:+.2f}%", "최근 4시간 변화(크기 = 4시간 σ 배수)")
        r24 = ret(h1, 24)
        if sd_h and r24 is not None:
            out["mom_1d"] = (clamp(r24 / (sd_h * math.sqrt(24))), f"{r24 * 100:+.2f}%", "최근 1일 변화")
    if len(d1) > 60:
        rd = [d1[i][4] / d1[i - 1][4] - 1 for i in range(len(d1) - 90, len(d1))]
        sd_d = math.sqrt(sum(r * r for r in rd) / len(rd))
        for n, key in ((7, "tsmom_1w"), (28, "tsmom_4w")):
            r = ret(d1, n)
            if r is not None and sd_d:
                out[key] = (clamp(r / (sd_d * math.sqrt(n))), f"{r * 100:+.1f}%", f"{n}일 시계열 모멘텀")
    c4 = [b[4] for b in h4]
    e20, e50 = ema(c4, 20), ema(c4, 50)
    if e20 and e50 and px:
        z = 2 if px > e20 > e50 else 1 if px > e50 else -2 if px < e20 < e50 else -1 if px < e50 else 0
        out["ema_4h"] = (z, f"EMA20 {e20:,.4g} · EMA50 {e50:,.4g}", "4시간 EMA 정렬")
    cd = [b[4] for b in d1]
    d50, d200 = ema(cd, 50), ema(cd, 200)
    if d50 and d200 and px:
        z = 2 if px > d50 > d200 else 1 if px > d200 else -2 if px < d50 < d200 else -1 if px < d200 else 0
        out["ema_1d"] = (z, f"EMA50 {d50:,.4g} · EMA200 {d200:,.4g}", "일봉 EMA 정렬")

    # 파생·포지셔닝(쏠림은 반대 방향 위험 — 부호는 가중치 표가 정한다; 여기 z는 '롱 쏠림 +')
    fund = s.get("funding") or []
    if len(fund) >= 20:
        fz = zscore(fund[-1][1], [r[1] for r in fund[-90:]])
        if fz is not None:
            # 문헌상 비대칭: 극단 음수(숏 쏠림) 뒤 24시간 상승, 극단 양수는 거울 효과 없음(1~3개월 급락 위험만) → 꼬리를 나눈다
            out["funding_neg"] = (min(0.0, fz), f"{fund[-1][1]:+.4f}% (z {fz:+.1f})", "펀딩 음수 꼬리(숏이 냄) — z<0만")
            out["funding_pos"] = (max(0.0, fz), f"{fund[-1][1]:+.4f}% (z {fz:+.1f})", "펀딩 양수 꼬리(롱이 냄) — z>0만")
    oi = s.get("oi") or []
    if len(oi) > 300 and h1:
        o24 = oi[-1][1] / oi[-289][1] - 1 if oi[-289][1] else None
        p24 = ret(h1, 24)
        if o24 is not None and p24 is not None:
            # 가격·OI 같이 오름 = 신규 롱 쏠림(+), 같이 내림 = 롱 청산, 가격↑OI↓ = 숏 커버링
            crowd = clamp((o24 / 0.03) * (1 if p24 >= 0 else -1))
            out["oi_crowd"] = (crowd, f"OI {o24 * 100:+.1f}% · 가격 {p24 * 100:+.1f}%", "24시간 가격×OI(새 포지션 쏠림 방향 +롱)")
    lsr = s.get("lsr") or []
    if len(lsr) > 100:
        lz = zscore(lsr[-1][1], [r[1] for r in lsr[-4000:]])
        if lz is not None:
            out["lsr"] = (lz, f"{lsr[-1][1]:.2f}", "개인 롱숏비 15일 분포 z(롱 쏠림 +)")
    cvd = s.get("cvd") or []
    if len(cvd) > 100:
        net4 = sum(r[1] for r in cvd[-16:])
        nets = [sum(r[1] for r in cvd[i - 16:i]) for i in range(16, len(cvd), 4)]
        cz = zscore(net4, nets)
        if cz is not None:
            out["cvd_4h"] = (cz, f"{net4:+,.4g}", "4시간 테이커 순매수 z")
    bk = extra["book"].get(sym)
    if bk and now - bk.get("at", 0) < 60:
        sb = sum(r[1] for r in bk["b"][:20])
        sa = sum(r[1] for r in bk["a"][:20])
        if sb + sa > 0:
            imb = sb / (sb + sa)
            out["book_imb"] = (clamp((imb - 0.5) / 0.15), f"매수 {imb * 100:.0f}%", "호가 20단 잔량 불균형")
    lp = extra["liq_prints"].get(sym)
    if lp and lp.get("sums"):
        h4s = lp["sums"].get("h4") or {}
        tot = (h4s.get("long") or 0) + (h4s.get("short") or 0)
        if tot > 0:
            # 롱이 많이 청산됨 = 아래로 쏠려 털림(+면 숏 청산 우세 = 위로 털림)
            out["liq_real"] = (clamp(((h4s.get("short") or 0) - (h4s.get("long") or 0)) / tot * 2), f"롱 ${h4s.get('long', 0) / 1e6:.2f}M · 숏 ${h4s.get('short', 0) / 1e6:.2f}M", "4시간 실제 청산(OKX) — 숏 청산 우세 +")
    lb = extra["liq_bucket"].get(sym)
    if lb and px:
        up = sum(q[3] for q in lb if px < q[0] < px * 1.03)
        dn = sum(q[2] for q in lb if px * 0.97 < q[1] <= px)
        if up + dn > 0:
            out["liq_magnet"] = (clamp((up - dn) / (up + dn) * 2), f"위 {up / (up + dn) * 100:.0f}% · 아래 {dn / (up + dn) * 100:.0f}%", "±3% 청산 추정 군집(위가 크면 +)")
    wh = (extra["whales"] or {}).get("per_symbol", {}).get(sym)
    if wh:
        tot = wh["long_usd"] + wh["short_usd"]
        if tot > 0:
            share = (wh["long_usd"] - wh["short_usd"]) / tot
            conc = wh.get("top1_share") or 0
            out["whales"] = (clamp(share * 2 * (1 - min(0.8, conc))), f"롱 ${wh['long_usd'] / 1e6:.0f}M · 숏 ${wh['short_usd'] / 1e6:.0f}M · 최대 {conc * 100:.0f}%", "하이퍼리퀴드 상위 지갑 순포지션(집중도만큼 감쇠)")

    # 옵션(BTC만)
    opt = m.get("opt") if sym == "BTC" else None
    if opt:
        if opt.get("pc_oi") is not None:
            out["opt_pc"] = (clamp((0.8 - opt["pc_oi"]) / 0.2), f"{opt['pc_oi']:.2f}", "풋/콜 미결제(콜 쏠림 +)")
        # 25델타 스큐(만기 30~180일 평균, + = 풋이 비쌈) → 콜이 비쌀수록 + (risk reversal 부호 추정)
        sk = [t[3] for t in (opt.get("term_rows") or []) if t[3] is not None and 30 <= t[1] <= 180]
        if sk:
            v = sum(sk) / len(sk)
            out["opt_skew"] = (clamp(-v / 3), f"{v:+.1f}%p", "25델타 스큐 30~180일(풋 비쌈 = −)")
    # 거시·심리(심볼 공통)
    fg = m.get("fear_greed") or []
    if fg:
        v = fg[-1][1]
        out["fear_greed"] = (clamp((v - 50) / 20), f"{v}", "공포·탐욕 수준(탐욕 +)")
        out["fg_fear"] = (min(0.0, clamp((v - 25) / 15)), f"{v}", "극단 공포 꼬리(25 아래만, 깊을수록 −)")
    sc = m.get("stablecoin") or []
    if len(sc) > 31:
        g = sc[-1][1] / sc[-31][1] - 1
        out["stable_30d"] = (clamp(g / 0.02), f"{g * 100:+.1f}%", "스테이블 공급 30일")
    us = m.get("us_daily") or {}
    unit = lambda v: None if v is None else (float(v) / 1e8 if abs(float(v)) > 1e5 else float(v))  # noqa: E731 — 피드 값은 ×1e8 정수
    dx = [unit(r[1]) for r in us.get("DTWEXBGS", []) if r[1] is not None]
    if len(dx) > 22:
        try:
            g = float(dx[-1]) / float(dx[-22]) - 1
            out["dxy_1m"] = (clamp(g / 0.015), f"{g * 100:+.2f}%", "달러지수 1개월(달러 강세 +)")
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    vx = [unit(r[1]) for r in us.get("VIXCLS", []) if r[1] is not None]
    if vx:
        try:
            v = float(vx[-1])
            out["vix"] = (clamp((v - 18) / 6), f"{v:.1f}", "VIX(높음 +)")
        except (TypeError, ValueError):
            pass
    return out


# ── 변동성(HAR-RV + DVOL + 이벤트 + 감마) ──
def vol_forecast(sym: str, s: dict, m: dict, pri: dict, now: float, hours: int, extra: dict) -> dict | None:
    h1 = closed(s.get("h1") or [], 3600, now)
    if len(h1) < 24 * 30:
        return None
    r = [math.log(h1[i][4] / h1[i - 1][4]) for i in range(1, len(h1)) if h1[i - 1][4] > 0 and h1[i][4] > 0]
    days = [sum(x * x for x in r[i:i + 24]) for i in range(len(r) - 24 * 30, len(r), 24)]  # 최근 30일 일별 실현 분산
    if len(days) < 30:
        return None
    har = pri["vol"]["har"]
    rv_d, rv_w, rv_m = days[-1], sum(days[-7:]) / 7, sum(days) / len(days)
    bsum = har["bd"] + har["bw"] + har["bm"]
    rv_next = (1 - bsum) * rv_m + har["bd"] * rv_d + har["bw"] * rv_w + har["bm"] * rv_m  # 수준 HAR, 절편 = 30일 평균으로 되돌림
    rv_next = max(rv_next, 0.25 * rv_m)
    var_h = rv_next * hours / 24
    why = [f"HAR-RV 하루 σ {math.sqrt(rv_next) * 100:.2f}%"]
    opt = m.get("opt") if sym == "BTC" else None
    if opt and opt.get("dvol"):
        hz = "short" if hours <= 4 else "mid" if hours <= 24 else "long"
        w = pri["vol"]["iv_weight"][hz]
        iv = opt["dvol"] / 100 * pri["vol"]["vrp_vol_ratio"]  # 변동성 위험 프리미엄 빼기(BTC 내재 > 실현)
        var_iv = iv * iv * hours / (365 * 24)
        var_h = w * var_iv + (1 - w) * var_h
        why.append(f"내재 DVOL {opt['dvol']:.1f}(프리미엄 뺀 {iv * 100:.1f})과 {w:.0%} 섞음")
    ev = [u for u in ((m.get("macro") or {}).get("up") or []) if now < u["t"] <= now + hours * 3600]
    for u in ev:
        mult = pri["vol"]["event_hour_mult"].get(u["kind"], pri["vol"]["event_hour_mult"]["default"])
        var_h *= 1 + (mult * mult - 1) / hours  # 발표 1시간의 분산만 커진다(나머지 시간은 그대로)
    if ev:
        why.append(f"{', '.join(sorted({u['kind'] for u in ev}))} 발표가 지평 안(발표 1시간 ×{max(pri['vol']['event_hour_mult'].get(u['kind'], pri['vol']['event_hour_mult']['default']) for u in ev)})")
    if opt and opt.get("flip"):
        px = (s.get("m1") or [[0, 0, 0, 0, opt.get("spot")]])[-1][4]
        g = pri["vol"]["neg_gamma_mult"] if px and px < opt["flip"] else pri["vol"]["pos_gamma_mult"]
        var_h *= g * g
        why.append(f"감마 반전 {opt['flip']:,.0f} {'아래' if px < opt['flip'] else '위'} ×{g}")
    sig = math.sqrt(var_h)
    base = math.sqrt(rv_m * hours / 24)
    ratio = sig / base if base else 1
    regime = "확대" if ratio >= 1.2 else "축소" if ratio <= 0.8 else "보통"
    return {"sigma_pct": round(sig * 100, 3), "base_pct": round(base * 100, 3), "ratio": round(ratio, 2), "regime": regime, "why": why}


def expand_dir(sig: dict, pri: dict, hz: str) -> dict:
    """변동성이 커질 때 어느 쪽일지(추정): 쏠린 쪽이 털리는 방향 + 청산 군집 쪽 + 스큐 + 고래."""
    w = pri["expand_dir"]
    acc = 0.0
    used = []
    for k, sign in w.items():
        if k in sig and sig[k][0] is not None:
            acc += sign * sig[k][0]
            used.append(k)
    if not used:
        return {"dir": None, "p": None, "used": []}
    sc = clamp(acc / max(1, len(used)))
    p = 0.5 + pri["expand_p_per_unit"] * sc
    return {"dir": "up" if sc > 0.15 else "down" if sc < -0.15 else None, "p": round(p, 3), "used": used}


# ── 예측 합치기 ──
def combine(sig: dict, pri: dict, hz: str) -> dict:
    rows = []
    num = den = 0.0
    for key, meta in pri["signals"].items():
        w = meta["w"].get(hz, 0)
        if key not in sig:
            rows.append({"key": key, "name": meta["name"], "group": meta["group"], "w": w, "z": None, "val": None, "contrib": 0, "note": "입력 없음", "src": meta["src"]})
            continue
        z, val, note = sig[key]
        c = w * z
        if w:
            num += c
            den += abs(w)
        rows.append({"key": key, "name": meta["name"], "group": meta["group"], "w": w, "z": round(z, 2), "val": val, "contrib": round(c, 3), "note": note, "src": meta["src"]})
    score = num / den if den else 0.0  # −2~+2
    p_up = 0.5 + pri["p_per_unit"][hz] * score
    rows.sort(key=lambda r: -abs(r["contrib"]))
    return {"score": round(score, 3), "p_up": round(min(0.9, max(0.1, p_up)), 3), "rows": rows, "weight_sum": round(den, 2)}


def arrow_of(score: float, eng: dict | None) -> str:
    """화살표: 예측 점수(이 지평)로 기울기, 엔진이 전환 중이면 꺾임 모양."""
    trans = bool(eng) and eng.get("direction") == "Transition"
    if score >= 0.6:
        return "up"
    if score <= -0.6:
        return "down"
    if score >= 0.2:
        return "flatUp" if trans else "upFlat"
    if score <= -0.2:
        return "flatDown" if trans else "downFlat"
    return "bent" if trans else "flat"


# ── 기록·채점(저장 행 ac) ──
def ledger_files() -> list[Path]:
    return sorted(LEDGER.glob("*.jsonl"))


def append_ledger(recs: list[dict], now: float) -> None:
    LEDGER.mkdir(parents=True, exist_ok=True)
    if sum(f.stat().st_size for f in ledger_files()) > 50 * 1024 * 1024:  # 행 ac 상한
        print("[forecast] WARNING ledger over 50MB cap — not appending")
        return
    p = LEDGER /(time.strftime("%Y-%m", time.gmtime(now)) + ".jsonl")
    with p.open("a", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    files = ledger_files()
    for old in files[:-LEDGER_KEEP_MONTHS]:  # 보존 6개월(행 ac) — 데스크 분석 기록, 매매 증거 아님
        old.unlink(missing_ok=True)


def price_path(s: dict, t0: float, t1: float) -> tuple[float, float, float] | None:
    """t0 이후 t1까지 마감한 1분봉(없으면 1시간봉)의 종가·고가·저가."""
    for key, dur in (("m1", 60), ("h1", 3600)):
        bars = [b for b in (s.get(key) or []) if b[0] >= t0 and b[0] + dur <= t1]
        if bars and bars[0][0] - t0 <= dur:
            return bars[-1][4], max(b[2] for b in bars), min(b[3] for b in bars)
    return None


def scorecard(sym: str, s: dict, now: float) -> dict:
    out = {}
    recs = []
    for p in ledger_files():
        try:
            recs += [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
        except Exception:  # noqa: BLE001
            continue
    for hz, hours in HZ.items():
        rs = [r for r in recs if r["sym"] == sym and r["hz"] == hz and r["t"] + hours * 3600 <= now]
        # 같은 지평 안에서 겹치는 예측은 지평 간격마다 하나만 센다(자기상관 부풀림 방지)
        picked, last_t = [], -1e18
        for r in sorted(rs, key=lambda r: r["t"]):
            if r["t"] - last_t >= hours * 3600:
                picked.append(r)
                last_t = r["t"]
        n = hit = inband = 0
        brier = 0.0
        for r in picked:
            pp = price_path(s, r["t"], r["t"] + hours * 3600)
            if not pp:
                continue
            close, hi, lo = pp
            up = close > r["px"]
            n += 1
            hit += int((r["p_up"] >= 0.5) == up)
            brier += (r["p_up"] - (1.0 if up else 0.0)) ** 2
            if r.get("sigma_pct"):
                inband += int(abs(close / r["px"] - 1) * 100 <= r["sigma_pct"])
        out[hz] = {"n": n, "need": MIN_SCORED, "status": "검증 전" if n < MIN_SCORED else "검증 중",
                   "hit": round(hit / n, 3) if n else None, "brier": round(brier / n, 4) if n else None,
                   "band": round(inband / n, 3) if n else None}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    now = time.time()
    probe = OUT / "BTC.json"
    if not args.force and probe.exists() and now - probe.stat().st_mtime < 14 * 60:
        print("[forecast] fresh (<15 min), skip")
        return 0
    pri = read_json(PRIORS)
    if not pri:
        print("[forecast] priors missing:", PRIORS)
        return 0
    m = read_json(FEED / "market.json") or {}
    if m.get("opt"):
        m["opt"]["term_rows"] = m["opt"].get("term") or []
    trend_rows = [r for r in rm_rows("map") if r.get("kind") == "TREND"]
    trend = {(r.get("symbol"), r.get("tf")): r for r in trend_rows}
    bias = {}
    for r in sorted(trend_rows, key=lambda r: r.get("available_at_us") or 0):
        if r.get("map_bias"):
            bias[r.get("symbol")] = r["map_bias"]
    dv = rm_rows("derivs")
    e8 = lambda v: None if v is None else int(v) / 1e8  # noqa: E731
    liq_bucket = {}
    for r in dv:
        if r.get("kind") == "LIQ_BUCKET":
            liq_bucket.setdefault(r.get("symbol"), []).append([e8(r.get("lo_e8")), e8(r.get("hi_e8")), e8(r.get("long_liq_e8")) or 0, e8(r.get("short_liq_e8")) or 0])
    extra = {"trend": trend, "bias": bias, "liq_bucket": liq_bucket, "whales": read_json(FEED / "hl_whales.json"),
             "book": {x: read_json(FEED / "book" / f"{x}.json") for x in SYMS}, "liq_prints": {x: read_json(FEED / "liq_prints" / f"{x}.json") for x in SYMS}}
    recs = []
    for sym in SYMS:
        s = read_json(FEED / "sym" / f"{sym}.json")
        if not s:
            continue
        try:
            sig = signals(sym, s, m, extra, now)
            px = closed(s.get("m1") or [], 60, now)[-1][4]
            res = {"at": int(now), "sym": sym, "px": px, "priors_version": pri.get("version"), "horizons": {}}
            for hz, hours in HZ.items():
                c = combine(sig, pri, hz)
                vol = vol_forecast(sym, s, m, pri, now, hours, extra)
                ed = expand_dir(sig, pri, hz)
                eng = trend.get((sym, "H1" if hz == "short" else "H4")) if hz != "long" else None
                c["arrow"] = arrow_of(c["score"], eng)
                c["vol"] = vol
                c["expand"] = ed
                c["hours"] = hours
                res["horizons"][hz] = c
                recs.append({"t": int(now), "sym": sym, "hz": hz, "px": px, "p_up": c["p_up"], "score": c["score"],
                             "sigma_pct": vol["sigma_pct"] if vol else None, "expand": ed["dir"], "pv": pri.get("version")})
            sc = scorecard(sym, s, now)
            for hz in HZ:
                res["horizons"][hz]["scorecard"] = sc[hz]
            write_atomic(OUT / f"{sym}.json", res)
            print(f"[forecast] {sym} " + " ".join(f"{hz} p_up {res['horizons'][hz]['p_up']:.2f} σ {res['horizons'][hz]['vol']['sigma_pct'] if res['horizons'][hz]['vol'] else '—'}%" for hz in HZ))
        except Exception as e:  # noqa: BLE001 — 한 심볼 실패는 이전 파일 유지
            print(f"[forecast] {sym} failed: {e}")
    if recs:
        append_ledger(recs, now)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
