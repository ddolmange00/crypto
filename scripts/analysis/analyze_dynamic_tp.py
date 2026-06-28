#!/usr/bin/env python3
"""동적 TP 보정 cohort — "모멘텀 regime 별 *도달가능* TP 깊이가 다른가" 측정 (청산 깊이 모멘텀축).

dynamic_tp 메모리 공백①: TP1/2 가 고정 RR geometry → 거래량/OI 모멘텀 무시. exit_depth(구조축)가
"TP 가 구조 너머" 측정했으면(라이브 전부 beyond), 본 분석기는 **모멘텀축** = "이 진입의 추진력
(rvol·OI)이 TP 를 *얼마나 멀리* 끌고 갈 수 있나(도달가능 깊이=MFE peak_r)"를 모멘텀 버킷별로 측정.

## 0-A 정직 (불가침)
- **TP 깊이 인자(rvol→배수)를 하드코딩하지 않는다.** 모멘텀 버킷별 *실제 도달 깊이*(peak_r 분위수)를
  raw 로 emit → 그게 보정 SSOT. 동적 TP enforce(모멘텀별 TP 깊이) 는 이 분포 + backtest + codex 후에만.
- peak_r = mfe_path max(current_r) (보유 중 실현 MFE). SL-out(net≤−0.95)은 도달가능 깊이 무의미 → 제외.
- ⚠️ peak_r 는 도달가능 *상한*(실현 보장 X) — post-exit drift(B4 정직평결)와 같이 "더 들면 best"
  편향. 따라서 깊이 분포는 *상한 참고*이고, 실 net-R 개선은 backtest 가 입증(uncalibrated enforce 금지).

## 측정
모멘텀 버킷 = rvol_15m(dry<1.0 / normal 1.0~2.0 / surge≥2.0). 버킷별 peak_r P25/P50/P75 + net-R.
가설: 버킷별 도달깊이 P50 가 *유의하게 다르면* → 동적 TP(모멘텀별 깊이) 정당. 평탄하면 고정 TP 충분.

join: entry_decisions(rvol_15m·eqr_room_fav_r) + mfe_path(peak_r) + reconstructor(net_r SSOT). venue=paper.
Read-only. Usage: python3 scripts/analyze_dynamic_tp.py [--venue paper] [--json] [--min-n 20]
"""
from __future__ import annotations

import argparse
import json
import math
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원
ENTRY_DECISIONS = Settings.entry_decisions_path
MFE_PATH = Settings.mfe_path_log_path
TRADE_LOG = Settings.trade_log_path


def _rvol_bucket(rvol):
    try:
        x = float(rvol)
    except (TypeError, ValueError):
        return None
    if x < 1.0:
        return "dry(<1.0)"
    if x < 2.0:
        return "normal(1-2)"
    return "surge(>=2.0)"


def _load_entry(path: Path):
    out = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            r = decode_record(json.loads(line))
        except json.JSONDecodeError:
            continue
        ctx = r.get("context") or {}
        did = str(r.get("decision_id") or "")
        bucket = _rvol_bucket(ctx.get("rvol_15m"))
        if did and bucket is not None:
            out[did] = {"rvol_bucket": bucket, "room_fav_r": ctx.get("eqr_room_fav_r")}
    return out


def _peak_r_by_decision(path: Path):
    peak = {}
    if not path.exists():
        return peak
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        did = str(r.get("decision_id") or "")
        cr = r.get("current_r")
        if did and isinstance(cr, (int, float)) and math.isfinite(cr):
            peak[did] = max(peak.get(did, cr), float(cr))
    return peak


def _netr_by_decision(venue: str):
    try:
        from engine.learn.review.position_reconstructor import build_learning_positions
    except ImportError:
        return {}
    if not TRADE_LOG.exists():
        return {}
    try:
        raw = json.loads(TRADE_LOG.read_text(encoding="utf-8"))
        trades = raw if isinstance(raw, list) else raw.get("trades", [])
    except (OSError, json.JSONDecodeError):
        return {}
    id_to_decision = {str(t.get("id")): str(t.get("decision_id"))
                      for t in trades if t.get("id") and t.get("decision_id")}
    try:
        positions = build_learning_positions(trades, venue=venue, apply_fill_guard=True)
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for pos in positions:
        did = id_to_decision.get(str(getattr(pos, "opener_id", "") or ""))
        nr = getattr(pos, "r_multiple_net", None)
        if did and nr is not None:
            out[did] = float(nr)
    return out


def _pctl(vals, q):
    vals = sorted(v for v in vals if v is not None and math.isfinite(v))
    if not vals:
        return None
    k = (len(vals) - 1) * q
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return round(vals[int(k)], 3)
    return round(vals[lo] + (vals[hi] - vals[lo]) * (k - lo), 3)


def _depth_stats(peaks, netrs):
    peaks = [p for p in peaks if p is not None and math.isfinite(p)]
    n = len(peaks)
    if n == 0:
        return {"n": 0}
    return {
        "n": n,
        "peak_r_p25": _pctl(peaks, 0.25),
        "peak_r_p50": _pctl(peaks, 0.50),
        "peak_r_p75": _pctl(peaks, 0.75),
        "net_r_mean": round(sum(netrs) / len(netrs), 4) if netrs else None,
    }


def analyze(*, venue: str = "paper", min_n: int = 20,
            entry_path: Path = ENTRY_DECISIONS, mfe_path: Path = MFE_PATH):
    entry = _load_entry(entry_path)
    peak = _peak_r_by_decision(mfe_path)
    netr = _netr_by_decision(venue)
    by_bucket_peak = defaultdict(list)
    by_bucket_netr = defaultdict(list)
    sl_out_by_bucket = defaultdict(int)   # 제외된 SL-out 수(survivorship 투명성, Codex S2)
    joined = 0
    for did, nr in netr.items():
        e = entry.get(did)
        pk = peak.get(did)
        if e is None or pk is None:
            continue
        b = e["rvol_bucket"]
        if nr <= -0.95:            # SL-out = 도달가능 깊이 무의미(제외, 0-A 정직)
            sl_out_by_bucket[b] += 1
            continue
        joined += 1
        by_bucket_peak[b].append(pk)
        by_bucket_netr[b].append(nr)

    buckets = {b: _depth_stats(by_bucket_peak[b], by_bucket_netr[b]) for b in sorted(by_bucket_peak)}
    # 게이트: dry·surge 둘 다 n≥min_n & peak_r_p50 가 유의하게 다름(차이 ≥ 0.5R) → 동적 TP 정당.
    dry = buckets.get("dry(<1.0)", {})
    surge = buckets.get("surge(>=2.0)", {})
    ready = False
    if dry.get("n", 0) >= min_n and surge.get("n", 0) >= min_n:
        d50, s50 = dry.get("peak_r_p50"), surge.get("peak_r_p50")
        if d50 is not None and s50 is not None and abs(s50 - d50) >= 0.5:
            ready = True
    if joined == 0:
        verdict = "데이터 없음 — 봇이 rvol_15m 계측 진입을 종료까지 누적해야(현재 join 0)"
    elif dry.get("n", 0) < min_n or surge.get("n", 0) < min_n:
        verdict = (f"INSUFFICIENT: dry n={dry.get('n', 0)}·surge n={surge.get('n', 0)} (둘 다 ≥{min_n}) "
                   f"— 누적 대기 (joined={joined})")
    elif ready:
        verdict = (f"동적 TP 정당: dry peak_r_p50={dry.get('peak_r_p50')} vs surge "
                   f"{surge.get('peak_r_p50')} (차≥0.5R) → 모멘텀별 *도달깊이* 유의 차 = TP 깊이를 모멘텀에 "
                   f"맞춰야. ⚠️ ① 깊이는 도달 *상한*(실현 보장X·post-exit drift 편향). ② **survivorship**: "
                   f"SL-out(net≤−0.95) 제외 표본이라 깊이 분포는 *생존 진입 조건부*(sl_out_excluded 참고) — "
                   f"무조건부 entry 전체로 해석 금지. enforce 는 backtest + /codex-quant 후, 깊이 인자는 본 "
                   f"분포가 결정(하드코딩 금지, 0-A).")
    else:
        verdict = (f"모멘텀별 깊이 평탄: dry p50={dry.get('peak_r_p50')} vs surge "
                   f"{surge.get('peak_r_p50')} (차<0.5R) → 고정 TP 깊이로 충분(동적화 이득 약함) 또는 "
                   f"버킷 재정의/표본 필요.")
    return {
        "venue": venue, "min_n": min_n, "joined": joined,
        "achievable_depth_by_rvol_bucket": buckets,
        "sl_out_excluded_by_bucket": dict(sl_out_by_bucket),   # survivorship 투명성(Codex S2)
        "dynamic_tp_gate_ready": ready,
        "verdict": verdict,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--min-n", type=int, default=20)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    res = analyze(venue=args.venue, min_n=args.min_n)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"dynamic-TP (도달가능 깊이 × 모멘텀) cohort — venue={res['venue']}, joined={res['joined']}")
    print("  도달가능 TP 깊이(peak_r=MFE) by rvol 버킷 (인자 하드코딩 금지 — 분포가 보정 SSOT):")
    for b, s in res["achievable_depth_by_rvol_bucket"].items():
        print(f"    {b:14s}: {s}")
    print(f"  ⚠️ SL-out 제외(survivorship 조건부): {res['sl_out_excluded_by_bucket']}")
    print(f"  dynamic_tp_gate_ready={res['dynamic_tp_gate_ready']}")
    print(f"  verdict: {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
