"""TERDIEN 지표 피드(2026-10-22 정민님 "우리만의 지표, TERDIEN 지표라고 이름 붙이게" · "TERDIEN은 모든 걸 다 가진 종합 신호").

종합 신호 = 연구 포트폴리오(+16,328%)가 실제로 잡는 매매 전부, 묶음마다 연구 그대로의 손절·목표·크기:
  · 추세 점수(A안 4H 5종) — 아래 점수 모델, 크기 1 + 2×점수
  · 강한 신호 6종(깃발·권총 롱·골든크로스·90일 신고가·일봉 20일 돌파·일봉 쌍바닥) — 강한 신호 점수 모델(CFTC 포함), 크기 1 + 2×점수
  · 상승장 숏 3종(4H 쌍봉·OI 동반 이탈·권총 숏) — BTC 일봉 EMA20 > EMA50 일 때만, 2 ATR 손절·3R, 크기 1
  · 1시간 신호 3종(깃발·골든크로스·90일 신고가, 롱) — 크기 0.5
  크기 = 1회 위험 1%의 배수. 신호 발생·결과는 데스크 신호 피드(signals/<SYM>.json, crypto_signal_marks)와 같은 판정 코드.

무엇: 연구에서 고정한 TERDIEN 점수 모델(data/research_v3/terdien_model.json — A안 4시간 추세 점수 + 안 쓰던 데이터
  CFTC 기관 포지션 4개·청산 추정 4개, 2025-03-27 이전 거래로 학습, 그 뒤 수정 없음)을 최근 봉에 그대로 적용한다.
  · 선: 4시간 봉 마감마다 "지금 롱/숏으로 들어가면 받을 점수"(표준화 z). 모델은 추세 신호가 뜬 자리로 학습했으므로
    신호가 없는 봉의 값은 참고용 맥락이다.
  · 표식: 추세 신호 5종(20봉 돌파·급등락 돌파·슈퍼트렌드 전환·50이평 돌파·권총)이 뜬 자리의 점수·등급·물량 배수,
    진입 기준가·손절(2 ATR)·목표(3R)·결과. 등급별 과거 성적(학습 안 쓴 구간·2026)을 함께 낸다.
데이터: 레이크(1분봉·OI·포지션·펀딩·CFTC·DVOL 등)가 봉인된 시각까지. 그 뒤 봉은 점수를 내지 않는다(data_end로 알림).
출력: data/runtime_v3/deskfeed/terdien/<SYM>.json (스냅샷 덮어쓰기). 데스크 표시 전용 — 엔진 매매에 쓰지 않는다.
주기: crypto_desk_feed.run_side_feeds()가 부르고, 30분 안 갱신이면 건너뛴다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import polars as pl

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "research"))
SHOW_DAYS = 150
_start = (datetime.now(timezone.utc) - timedelta(days=SHOW_DAYS)).strftime("%Y-%m-%d")
_end = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d")
os.environ["EDGE_START"], os.environ["EDGE_END"], os.environ["EDGE_TAG"] = _start, _end, "_live"
import duckdb  # noqa: E402
import edge_scan as E  # noqa: E402
import trend_combo as TC  # noqa: E402
import new_data_scan as NDS  # noqa: E402
from feature_scan import features_for  # noqa: E402
from score_wf import attach_new  # noqa: E402
from sleeve_score import ext_series  # noqa: E402

OUT = ROOT / "data" / "runtime_v3" / "deskfeed" / "terdien"
MODEL = ROOT / "data" / "research_v3" / "terdien_model.json"
SYMS = ["BTC", "ETH", "SOL", "XRP"]  # 연구 종목(BNB는 추세 전략이 손실이라 제외)
MIN_AGE_S = 30 * 60
SIG_KO = {"DON20": ("20봉 돌파", "20봉 이탈"), "VOLBRK": ("급등 돌파", "급락 이탈"), "SUPERTREND": ("슈퍼트렌드 상승 전환", "슈퍼트렌드 하락 전환"),
          "MA": ("50이평 돌파", "50이평 이탈"), "PISTOL": ("권총 롱", "권총 숏")}
SIGNALS = list(SIG_KO)
SIG_MODEL = ROOT / "data" / "research_v3" / "terdien_sig_model.json"
SIGFEED = ROOT / "data" / "runtime_v3" / "deskfeed" / "signals"
STRONG_NAME = {"깃발|4H|롱": "깃발", "PIS_LONG": "권총 롱", "골든데드크로스|4H|롱": "골든크로스", "90일신고가|4H|롱": "90일 신고가",
               "D1_LONG": "일봉 20일 돌파", "쌍바닥쌍봉|1D|롱": "일봉 쌍바닥"}
SHU_NAME = {"쌍바닥쌍봉|4H|숏": "쌍봉", "OI동반돌파|4H|숏": "OI 동반 이탈", "PIS_SHORT": "권총 숏"}
H1_NAME = {"H1|깃발": "깃발 · 1시간", "H1|골든데드크로스": "골든크로스 · 1시간", "H1|90일신고가": "90일 신고가 · 1시간"}
STATUS = {"진행 중": "진행 중", "목표 도달": "익절", "추적 익절": "익절", "본절": "본절", "손절": "손절", "기간 만료": "60일 만료"}


def write_atomic(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=float), encoding="utf-8")
    os.replace(tmp, path)


def score(rows: list, M: dict) -> np.ndarray:
    for r in rows:
        for s in SIGNALS:
            r[f"sig_{s}"] = r.get("signal") == s
    X = np.array([[float(r[f]) if r.get(f) is not None else np.nan for f in M["feats"]] for r in rows])
    Z = np.nan_to_num((X - np.array(M["mu"])) / np.array(M["sd"]))
    return (Z @ np.array(M["coef"]) + M["intercept"] - M["smu"]) / M["ssd"]


def grade(z: float, M: dict) -> str:
    return next(g for g, lo, hi in M["grades"]["cut"] if lo <= z < hi)


SRC_KO = {"positioning_1m": "상위·계정 롱숏비", "funding_1m": "펀딩", "open_interest_hist_1m": "미결제약정", "bars_1m": "1분봉"}


def source_ends(sym: str, con) -> dict:
    """원천별 마지막 사용 가능 시각(초). 점수는 as-of로 채우므로 늦게 끝난 원천은 그 시각 값이 계속 쓰인다 — 화면에 밝힌다."""
    out = {}
    for k in SRC_KO:
        try:
            out[SRC_KO[k]] = int(con.execute(f"select epoch(max(available_at))::BIGINT from read_parquet('{E.lake(sym)}/{sym}/{k}/year=2026/*/*.parquet')").fetchone()[0])
        except Exception:  # noqa: BLE001 — 원천 없음
            out[SRC_KO[k]] = None
    lake = E.ROOT + "/data/lake"
    for name, f, key in (("CFTC 기관 포지션", "positioning/cftc_tff_btc.v1.json", "release_at_us"), ("DVOL", "options/dvol_btc.v1.json", "at_us"), ("공포탐욕", "sentiment/fear_greed.v1.json", "available_at_us")):
        try:
            rows = json.load(open(os.path.join(lake, f), encoding="utf-8"))["rows"]
            out[name] = max(int(r[key]) for r in rows if r.get(key)) // 10**6
        except (OSError, ValueError, KeyError):
            out[name] = None
    return out


def group_stats() -> dict:
    """묶음·신호별 과거 성적(학습 안 쓴 구간 2023-02~2025-03 · 2026) — 연구 결과 파일에서."""
    out = {}; OUTD = Path(E.OUT); lo, hi = 1675209600 * 10**6, 1742947200 * 10**6  # 2023-02-01 · 2025-03-26
    st = lambda x: dict(n=int(len(x)), win=float((x > 0).mean()) if len(x) else None, mean_r=float(x.mean()) if len(x) else None)
    try:
        for tag, key in (("", "oos"), ("_2026", "y2026")):
            d = pl.read_parquet(OUTD / f"signal_mgmt{tag}.parquet").filter(pl.col("id").is_in(list(SHU_NAME)) & (pl.col("stop") == "ATR2") & (pl.col("mode") == "TP3"))
            if not tag:
                d = d.filter((pl.col("t_in") >= lo) & (pl.col("t_in") < hi))
            from dd_analysis import btc_daily_trend
            ct, tr = btc_daily_trend()  # 상승장(BTC 일봉 EMA20 > EMA50)일 때만 — 포트폴리오 규칙과 같은 조건의 성적
            up = lambda t: tr[max(0, int(np.searchsorted(ct, t, side="right")) - 1)] == 1
            d = d.filter(pl.Series([up(t) for t in d["t_in"].to_list()]))
            for i in SHU_NAME:
                out.setdefault(i, {})[key] = st(d.filter(pl.col("id") == i)["first"].to_numpy())
            h = pl.read_parquet(OUTD / f"pattern_lab_1H{tag}.parquet")
            for (pat, stop, ex), i in zip([("깃발", "STRUCT", "tp3"), ("골든데드크로스", "ATR2", "tp3"), ("90일신고가", "STRUCT", "추적")], H1_NAME):
                g = h.filter((pl.col("pattern") == pat) & (pl.col("dir") == "롱") & (pl.col("stop") == stop) & (pl.col("exit") == ex))
                if not tag:
                    g = g.filter((pl.col("t") >= lo) & (pl.col("t") < hi))
                out.setdefault(i, {})[key] = st(g["net"].to_numpy())
            z = pl.read_parquet(OUTD / f"sig_score_{'oos' if not tag else '2026'}_cftc.parquet")
            for g, a, b in (("상", 0.5, 99), ("중", -0.5, 0.5), ("하", -99, -0.5)):
                out.setdefault("강한신호", {}).setdefault(key, {})[g] = st(z.filter((pl.col("z") >= a) & (pl.col("z") < b))["net"].to_numpy())
    except Exception as e:  # noqa: BLE001 — 성적표만 빠진다
        out["error"] = repr(e)
    return out


def btc_regime() -> tuple:
    """BTC 일봉 EMA20 − EMA50 부호(일봉 마감 시각 기준) — 데스크 피드 일봉(레이크 + 공개 시세)."""
    try:
        d = json.loads((ROOT / "data" / "runtime_v3" / "deskfeed" / "sym" / "BTC.json").read_text(encoding="utf-8"))["d1long"]
        t = np.array([r[0] for r in d], np.int64) + 86400; c = np.array([r[4] for r in d], float)
        return t, np.sign(E.ema(c, 20) - E.ema(c, 50))
    except (OSError, ValueError, KeyError):
        return np.array([], np.int64), np.array([])


def other_marks(sym: str, SM: dict, ext: dict, N: pl.DataFrame, con, data_end_s: int, reg) -> list:
    """강한 신호 · 상승장 숏 · 1시간 신호(데스크 신호 피드 판정 그대로) → TERDIEN 표식."""
    try:
        doc = json.loads((SIGFEED / f"{sym}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    strong = [m for m in doc.get("marks", []) if m["id"] in STRONG_NAME]
    if strong and SM:
        rows = [dict(sym=sym, t=int(m["t"]) * 10**6, long=m["dir"] == "롱", id=m["id"]) for m in strong]
        F = features_for(sym, rows, con, ext)
        for r in F:
            for i, sid in enumerate(SM["ids"]):
                r[f"id_{i}"] = r["id"] == sid
        attach_new(F, N, SM["new"])
        X = np.array([[float(r[f]) if r.get(f) is not None else np.nan for f in SM["feats"]] for r in F])
        z = (np.nan_to_num((X - np.array(SM["mu"])) / np.array(SM["sd"])) @ np.array(SM["coef"]) + SM["intercept"] - SM["smu"]) / SM["ssd"]
        for m, v in zip(strong, z):
            v = None if m["t"] > data_end_s else float(v)  # 레이크(점수 원천)가 아직 이 봉까지 안 왔다 — 점수 대기, 기본 크기
            out.append(dict(m, group="강한 신호", name=STRONG_NAME[m["id"]], z=None if v is None else round(v, 2),
                            grade="대기" if v is None else ("상" if v >= 0.5 else "중" if v >= -0.5 else "하"),
                            size=1.0 if v is None else round(float(np.clip(1 + 2 * v, 0, 10)), 1)))
    rt, rv = reg
    for m in doc.get("marks", []):
        if m["id"] not in SHU_NAME or "atr2" not in m:
            continue
        j = int(np.searchsorted(rt, m["t"], side="right") - 1)
        if j < 0 or rv[j] != 1:
            continue  # 상승장에서만(연구 규칙)
        a2 = m["atr2"]
        out.append(dict(m, stop=a2["stop"], target=a2["target"], state=a2["state"], exit_t=a2["exit_t"], r=a2["r"], group="상승장 숏", name=SHU_NAME[m["id"]], z=None, grade="고정", size=1.0))
    for m in doc.get("h1", []):
        if m["id"] in H1_NAME:
            out.append(dict(m, group="1시간", name=H1_NAME[m["id"]], z=None, grade="고정", size=0.5))
    return [dict(t=int(m["t"]), sig=m["id"], name=m["name"], group=m["group"], tf=m["tf"], long=m["dir"] == "롱", z=m["z"], grade=m["grade"], size=m["size"],
                 entry=float(m["entry"]), stop=float(m["stop"]), target=None if m.get("target") is None else float(m["target"]),
                 status=STATUS.get(m["state"], m["state"]), r=m.get("r"), exit_t=m.get("exit_t"), taken=True, geo=m.get("geo") or [],
                 trail=m.get("exit_rule") == "추적") for m in out]


def feed_for(sym: str, M: dict, ext: dict, mac: dict, con, SM: dict = None, reg=None) -> dict:
    m1 = E.load_1m(sym); data_end = int(m1["t"].max()) + 60 * 10**6
    bars = TC.scan(sym, every_bar=True).to_dicts()
    trades = TC.scan(sym).to_dicts()
    N = NDS.scan(sym, mac)
    rows = features_for(sym, bars + trades, con, ext); attach_new(rows, N, M["new"])
    z = score(rows, M); zb, zt = z[:len(bars)], z[len(bars):]
    line = {}
    for r, v in zip(bars, zb):
        line.setdefault(r["t"], [None, None])[0 if r["long"] else 1] = round(float(v), 3)
    b4 = E.resample(m1, 240); bct = b4["close_t"].to_numpy(); atr = E.wilder_atr(b4)
    t1, o1 = m1["t"].to_numpy(), m1["o"].to_numpy()
    marks = []; busy = 0  # A안은 종목당 한 번에 하나(먼저 뜬 신호) — taken = 실제로 잡는 매매
    for r, v in sorted(zip(trades, zt), key=lambda x: x[0]["t"]):
        k = int(np.searchsorted(bct, r["t"], side="right") - 1); i = int(np.searchsorted(t1, r["t"], side="left"))
        if i >= len(t1) or k < 0:
            continue
        L = bool(r["long"]); s = 1 if L else -1; entry = float(o1[i]); R = 2 * float(atr[k])
        live = r["t_exit"] >= data_end - 2 * 60 * 10**6
        taken = r["t"] >= busy
        if taken:
            busy = r["t_exit"]
        marks.append(dict(t=r["t"] // 10**6, sig=r["signal"], name=SIG_KO[r["signal"]][0 if L else 1], group="추세 점수", tf="4H", long=L, z=round(float(v), 2), grade=grade(float(v), M),
                          size=round(float(np.clip(1 + 2 * v, 0, 10)), 1), entry=entry, stop=entry - s * R, target=entry + s * 3 * R,
                          status="진행 중" if live else ("60일 만료" if r["t_exit"] - r["t"] >= 60 * 86400 * 10**6 - 3600 * 10**6 else "익절" if r["net"] > 0.05 else "본절" if r["net"] > -0.3 else "손절"), r=None if live else round(float(r["net"]), 2),
                          exit_t=None if live else r["t_exit"] // 10**6, taken=taken))
    marks += other_marks(sym, SM, ext, N, con, data_end // 10**6, reg if reg is not None else (np.array([], np.int64), np.array([])))
    marks.sort(key=lambda m: m["t"])
    return dict(at=int(time.time()), data_end=data_end // 10**6, sources=source_ends(sym, con), line=[[t // 10**6, a, b] for t, (a, b) in sorted(line.items())], marks=marks)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true", help="한 번 실행(데스크 피드 잡이 부른다)")
    ap.add_argument("--force", action="store_true", help="30분 안 갱신이어도 다시 계산")
    args = ap.parse_args()
    probe = OUT / "BTC.json"
    if not args.force and probe.exists() and time.time() - probe.stat().st_mtime < MIN_AGE_S:
        return 0
    try:
        M = json.loads(MODEL.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"terdien model unreadable: {e}")
        return 1
    top = sorted(zip(M["feats"], M["coef"]), key=lambda x: -abs(x[1]))[:10]
    try:
        SM = json.loads(SIG_MODEL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        SM = None
    write_atomic(OUT / "model.json", dict(at=int(time.time()), trained_until=M["trained_until"], n_train=M["n_train"], grades=M["grades"],
                                          top=[[f, round(c, 3)] for f, c in top], groups=group_stats(), sig_model=SM is not None))
    reg = btc_regime()
    ext = ext_series(); mac = NDS.macro_series(); con = duckdb.connect()
    for sym in SYMS:
        t0 = time.time()
        try:
            doc = feed_for(sym, M, ext, mac, con, SM, reg)
        except Exception as e:  # noqa: BLE001 — keep the previous file, report the reason
            print(f"{sym}: terdien failed: {e!r}")
            continue
        write_atomic(OUT / f"{sym}.json", doc)
        print(f"{sym}: {len(doc['line'])} bars · {len(doc['marks'])} marks ({time.time() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
