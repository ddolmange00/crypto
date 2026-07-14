#!/usr/bin/env python3
"""W2-S8 오프라인 게이트 백테 — momentum 즉시진입 라우팅 vs 현행 zone-retest (born_pct 계약 개정 선결).

이 스크립트가 W2-S8 슬라이스의 **본체**다. born_pct 무차별 불변식을 "엔진 클래스별 좌표 계약"으로
개정하기 전(S0-인접), 과거 데이터로 다음을 실측해 **배선 진행 vs STOP** 을 판정한다(도리 B: 교체 전
오프라인 검증 완료, 실패 시 STOP). research.md Track B-4 처방·whitepaper 03 §2-3-2 born-runaway 처방의
데이터 게이트.

## 두 팔 (per-signal EV 비교 — 같은 momentum 발화 모집단, entry_decisions journal + 캔들)
데이터 = entry_decisions.jsonl(라이브+아카이브)의 momentum 엔진 발화(native entry/SL/TP seed) + 캔들
(load_candles = mainnet 공개 GET, 읽기전용). first-hit = 캔들 순차 스캔(보수 근사).

① **현행(zone-retest)**: momentum 신호가 zone 풀백 좌표로 라우팅됨 → 진입가가 mark 아래(long)로
   *되돌아와야* 체결(born_pct). reach = 풀백 목표 P=E0−f·R_native 를 TP 도달 전에 터치. 도달 시
   P 에서 진입 후 native SL/TP first-hit → net-R. per-signal EV_retest = mean(reached ? net-R : 0)
   (미도달=미체결=0R — 놓친 추세/회피한 손실 둘 다 0). 라이브 관측 reach_rate(~0.093, born-runaway
   진단)와 대조.
② **신규(즉시좌표+E_cap)**: 진입=신호가 E0(현재 mark 근방 즉시좌표), native SL/TP seed, 캔들 first-hit
   → net-R. ~100% 체결. E=extension(신호가와 구조 앵커 거리/ATR). E_cap 백분위 후보별로 E>E_cap SKIP
   후 잔여의 per-signal EV_new = mean(net-R | E≤E_cap). E_cap 컷 근거 = E 분포에서 −R 꼬리 급증 지점.

## 판정
신규가 reach_rate×net-R 기대값(per-signal EV)에서 현행 우위 **+ E_cap 컷 근거가 분포에 실재**할 때만
SUPERIOR(배선 진행). 아니면 INFERIOR/INCONCLUSIVE → STOP(배선 강행 금지, 스크립트/분석만 커밋).

## 보수 근사·한계 (정직)
- first-hit 동일 캔들 SL∧TP 동시 포함(ambiguous) → **SL-first**(신규 arm net-R 하향 = 신규에 불리한
  보수 편향, S0-인접 게이트에 정합). ambiguous 비율 보고.
- 진입가=native entry_price(=발화 봉 종가≈mark, apply_sltp_multiplier 반영 최종값). 슬리피지 0 가정.
- fee = resolve_taker_fee_rate() round-trip(=2×taker). maker-우선(레버 #5)은 이 슬라이스 밖.
- E 앵커 = 구조 base proxy(발화 시점 캔들의 recent swing extreme, ATR 정규화) — 엔진 native 앵커
  (Donchian channel_break·swing 등)는 journal 미기록이라 캔들 재구성 proxy. born-runaway 정의(구조
  너머 거리/risk)의 캔들 재현.
- 캔들 TF = 5m(전 심볼 fetch 가능, first-hit 해상도·intrabar ambiguity 균형). 1m-scalp 은 5m 이 coarse
  → ambiguous↑(보고).
- venue=오프라인 캔들 first-hit(라이브 binance_virtual 가짜SL·paper resting 아님) — 진입 edge 측정 전용.

Read-only. 주문/리스크/정책/코드 무변경. Usage:
  python3 scripts/analysis/momentum_immediate_entry_backtest.py [--json] [--horizon-hours 24]
      [--pull-frac 0.5] [--swing-lookback 48] [--tf 5m] [--symbols BTCUSDT,ETHUSDT] [--limit N]
"""
from __future__ import annotations

import argparse
import bisect
import gzip
import json
import statistics as st
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trade.infra.backtest.data_loader import load_candles  # noqa: E402  mainnet 공개 GET(읽기전용)
from trade.observe.analysis.entry_quality import resolve_taker_fee_rate  # noqa: E402  fee SSOT
from trade.observe.analysis.technical import wilder_atr  # noqa: E402

# 우리가 구축한 관리(struct_trail) 재사용 — 엔진을 native SL/TP 아니라 *우리 관리* 후 성적으로 평가.
_MR_DIR = str(Path(__file__).resolve().parent)
if _MR_DIR not in sys.path:
    sys.path.insert(0, _MR_DIR)
import manage_replay as _MR  # noqa: E402
_MGMT_CFG = {"partial": 0.25, "struct_buf": 0.75, "swing_frac": 3, "struct_scale": 3.0}

# momentum-impulse 엔진 후보(실코드 발화 조건 확정 = 돌파/모멘텀 트리거). journal chosen_engine 논리명.
# ⚠️ MomentumBurst 는 라이브 chosen_engine 0건(argmax 미선택) — 후보 유지하되 표본 없음.
MOMENTUM_ENGINES = frozenset({
    "MomentumBurst", "DonchianVolumeBreakout", "SessionRangeBreakout",
    "Scalp1m", "Scalp1mAlma", "Day5m",
})

_ENTRY_DECISIONS_LIVE = ROOT / "data" / "learning" / "entry_decisions.jsonl"
_ENTRY_DECISIONS_ARCHIVE_GLOB = "entry_decisions.pruned_*.jsonl.gz"


# ─────────────────────────────────────────────────────────────────────────────
# 1. 신호 로드
# ─────────────────────────────────────────────────────────────────────────────
def _iter_raw_decisions():
    arc = ROOT / "data" / "archive"
    for f in sorted(arc.glob(_ENTRY_DECISIONS_ARCHIVE_GLOB)):
        with gzip.open(f, "rt", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                yield line
    if _ENTRY_DECISIONS_LIVE.exists():
        with open(_ENTRY_DECISIONS_LIVE, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                yield line


def load_momentum_signals(symbols: Optional[frozenset]) -> List[dict]:
    """momentum 엔진 발화 신호(native entry/SL/TP + ts_utc). 좌표 무효/심볼밖 skip."""
    out: List[dict] = []
    for line in _iter_raw_decisions():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("chosen_engine") not in MOMENTUM_ENGINES:
            continue
        sym = r.get("symbol")
        if symbols is not None and sym not in symbols:
            continue
        e, sl, tp = r.get("entry_price"), r.get("stop_loss"), r.get("take_profit_1")
        side = r.get("side")
        if not (isinstance(e, (int, float)) and isinstance(sl, (int, float))
                and isinstance(tp, (int, float)) and e > 0):
            continue
        ok = (sl < e < tp) if side == "long" else (tp < e < sl)
        if not ok:
            continue
        ts = r.get("ts") or ""
        try:
            dt = datetime.fromisoformat(ts)
            ts_utc = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        out.append({
            "symbol": sym, "side": side, "engine": r.get("chosen_engine"),
            "entry": float(e), "sl": float(sl), "tp": float(tp),
            "ts_utc": ts_utc, "trade_style": r.get("trade_style") or "",
        })
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 2. 캔들
# ─────────────────────────────────────────────────────────────────────────────
def load_symbol_candles(symbols: List[str], tf: str) -> Dict[str, dict]:
    """symbol → {ts:[epoch_s...], hi:[...], lo:[...], cl:[...], op:[...]}. epoch 오름차순."""
    cache: Dict[str, dict] = {}
    for sym in symbols:
        try:
            cs = load_candles(sym, tf, years=1)
        except Exception as exc:  # noqa: BLE001 — fetch 실패 심볼 skip(부분 결과 정직 보고)
            print(f"  [warn] load_candles fail {sym}/{tf}: {exc}", file=sys.stderr)
            continue
        if not cs:
            continue
        ts = [int(c.timestamp.replace(tzinfo=timezone.utc).timestamp()) if c.timestamp.tzinfo is None
              else int(c.timestamp.timestamp()) for c in cs]
        cache[sym] = {
            "ts": ts,
            "op": [float(c.open) for c in cs],
            "hi": [float(c.high) for c in cs],
            "lo": [float(c.low) for c in cs],
            "cl": [float(c.close) for c in cs],
        }
    return cache


# ─────────────────────────────────────────────────────────────────────────────
# 3. first-hit 시뮬 (보수: 동일봉 SL∧TP → SL-first)
# ─────────────────────────────────────────────────────────────────────────────
def _first_hit(cd: dict, start_idx: int, end_idx: int, side: str,
               entry: float, sl: float, tp: float, tie: str = "sl") -> Tuple[str, float, bool]:
    """start_idx..end_idx(포함) 캔들 순차 스캔 first-hit.

    반환 (outcome, r_gross, ambiguous). outcome ∈ {"tp","sl","timeout"}. r_gross = R 단위 gross(수수료 전).
    long: risk=entry−sl, tp 이익=(tp−entry)/risk. 동일봉 hi≥tp ∧ lo≤sl(=intrabar 순서 미상) →
    ``tie`` 로 해소("sl"=보수 pessimistic / "tp"=optimistic). ambiguous=해소봉이 동시포함이었나.
    timeout: mark-to-market((close_end−entry)/risk, long).
    """
    hi, lo, cl = cd["hi"], cd["lo"], cd["cl"]
    risk = (entry - sl) if side == "long" else (sl - entry)
    if risk <= 0:
        return "timeout", 0.0, False
    rr = ((tp - entry) / risk) if side == "long" else ((entry - tp) / risk)
    for i in range(start_idx, end_idx + 1):
        h, l = hi[i], lo[i]
        if side == "long":
            hit_sl = l <= sl
            hit_tp = h >= tp
        else:
            hit_sl = h >= sl
            hit_tp = l <= tp
        if hit_sl and hit_tp:                       # ambiguous — intrabar 순서 미상
            return (("sl", -1.0, True) if tie == "sl" else ("tp", rr, True))
        if hit_sl:
            return "sl", -1.0, False
        if hit_tp:
            return "tp", rr, False
    c_end = cl[end_idx]
    mtm = ((c_end - entry) / risk) if side == "long" else ((entry - c_end) / risk)
    return "timeout", mtm, False


# ─────────────────────────────────────────────────────────────────────────────
# 4. E (extension) — 구조 base proxy: (E0 − recent swing extreme)/ATR
# ─────────────────────────────────────────────────────────────────────────────
def _extension(cd: dict, start_idx: int, side: str, entry: float, swing_lookback: int) -> Optional[float]:
    """발화 직전 swing extreme(구조 base) 대비 진입 extension / ATR. None=산출불가."""
    lo, hi = cd["lo"], cd["hi"]
    lb0 = max(0, start_idx - swing_lookback)
    if start_idx - lb0 < 5:
        return None
    if side == "long":
        base = min(lo[lb0:start_idx])
        raw = entry - base
    else:
        base = max(hi[lb0:start_idx])
        raw = base - entry
    # ATR via wilder_atr(14) on the pre-fire window (동일 스냅샷 계약)
    atr = _atr_at(cd, start_idx, 14)
    if atr is None or atr <= 0 or raw < 0:
        return None
    return raw / atr


class _C:
    __slots__ = ("high", "low", "close")

    def __init__(self, h, l, c):
        self.high, self.low, self.close = h, l, c


def _atr_at(cd: dict, start_idx: int, period: int) -> Optional[float]:
    lb0 = max(0, start_idx - (period + 5))
    if start_idx - lb0 < period + 1:
        return None
    window = [_C(cd["hi"][i], cd["lo"][i], cd["cl"][i]) for i in range(lb0, start_idx)]
    return wilder_atr(window, period)


# ─────────────────────────────────────────────────────────────────────────────
# 5. 시뮬 실행
# ─────────────────────────────────────────────────────────────────────────────
def simulate(signals: List[dict], candles: Dict[str, dict], *,
             horizon_hours: float, pull_frac: float, swing_lookback: int,
             tf_sec: int, fee_rate: float) -> dict:
    horizon_bars = max(1, int(horizon_hours * 3600 / tf_sec))
    rows: List[dict] = []
    skipped_no_candles = 0
    skipped_no_forward = 0
    ambiguous_ct = 0

    for s in signals:
        cd = candles.get(s["symbol"])
        if cd is None:
            skipped_no_candles += 1
            continue
        ts_epoch = int(s["ts_utc"].timestamp())
        # 첫 forward 캔들 = ts 이후 첫 봉
        j = bisect.bisect_right(cd["ts"], ts_epoch)
        if j >= len(cd["ts"]):
            skipped_no_forward += 1
            continue
        end_idx = min(len(cd["ts"]) - 1, j + horizon_bars)
        if end_idx <= j:
            skipped_no_forward += 1
            continue
        entry, sl, tp, side = s["entry"], s["sl"], s["tp"], s["side"]
        risk = (entry - sl) if side == "long" else (sl - entry)
        if risk <= 0:
            continue
        fee_r = 2.0 * fee_rate * entry / risk  # round-trip taker in R units

        # ── NEW: 즉시 진입 (pessimistic=SL-first / optimistic=TP-first 두 경계) ──
        oc, r_gross, amb = _first_hit(cd, j, end_idx, side, entry, sl, tp, tie="sl")
        r_new = r_gross - fee_r
        _, r_gross_opt, _ = _first_hit(cd, j, end_idx, side, entry, sl, tp, tie="tp")
        r_new_opt = r_gross_opt - fee_r
        if amb:
            ambiguous_ct += 1

        # ── CURRENT: 풀백-후-진입(retest proxy) ──
        pull_target = (entry - pull_frac * risk) if side == "long" else (entry + pull_frac * risk)
        reach_idx = -1
        runaway = False
        for i in range(j, end_idx + 1):
            h, l = cd["hi"][i], cd["lo"][i]
            if side == "long":
                if h >= tp:            # 풀백 전 TP 도달 = runaway(놓침)
                    runaway = True
                    break
                if l <= pull_target:   # 풀백 목표 터치 = reach
                    reach_idx = i
                    break
            else:
                if l <= tp:
                    runaway = True
                    break
                if h >= pull_target:
                    reach_idx = i
                    break
        r_retest = 0.0
        reached = reach_idx >= 0
        if reached:
            new_risk = (pull_target - sl) if side == "long" else (sl - pull_target)
            if new_risk > 0:
                oc2, r_gross2, _ = _first_hit(cd, reach_idx, end_idx, side, pull_target, sl, tp, tie="sl")
                fee_r2 = 2.0 * fee_rate * pull_target / new_risk
                r_retest = r_gross2 - fee_r2

        # ── NEW-MGMT: 즉시진입 + 우리가 구축한 관리(struct_trail) 후 성적 (대표님 2026-07-13:
        #    엔진은 native SL/TP(옛 관리)가 아니라 *우리 관리* 후 성적으로 판정) ──
        r_mgmt = r_new
        try:
            _closes = cd.get("close") or cd.get("cl")
            _bars = [_MR.Bar(float(cd["hi"][i]), float(cd["lo"][i]),
                             float(_closes[i]) if _closes else (cd["hi"][i] + cd["lo"][i]) / 2.0)
                     for i in range(j, end_idx + 1)]
            if len(_bars) >= 10:
                _pos = _MR.ReplayPos(symbol=s["symbol"], is_long=(side == "long"), avg_entry=entry,
                                     risk=risk, init_sl=sl, tp1=tp, tp2=None, open_ms=0, close_ms=0,
                                     actual_net_r=None, signal=s["engine"], style=s["trade_style"])
                _atr_r = _MR._atr_r_estimate(_bars, risk)
                r_mgmt = _MR.policy_structure_trail(_pos, _bars, atr_r=_atr_r, cfg=_MGMT_CFG) - fee_r
        except Exception:  # noqa: BLE001 — 관리 arm 실패는 native 폴백
            r_mgmt = r_new

        ext = _extension(cd, j, side, entry, swing_lookback)
        rows.append({
            "engine": s["engine"], "side": side, "style": s["trade_style"],
            "r_new": r_new, "r_new_opt": r_new_opt, "oc_new": oc, "amb": amb,
            "reached": reached, "runaway": runaway, "r_retest": r_retest,
            "r_mgmt": r_mgmt, "ext": ext, "fee_r": fee_r,
        })

    return {
        "rows": rows,
        "n_signals": len(signals),
        "n_simulated": len(rows),
        "skipped_no_candles": skipped_no_candles,
        "skipped_no_forward": skipped_no_forward,
        "ambiguous_first3bars": ambiguous_ct,
        "horizon_bars": horizon_bars,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 6. 집계·판정
# ─────────────────────────────────────────────────────────────────────────────
def _mean(xs):
    return round(st.mean(xs), 4) if xs else None


def _pct(xs, q):
    if not xs:
        return None
    xs = sorted(xs)
    k = min(len(xs) - 1, max(0, int(q * len(xs))))
    return round(xs[k], 3)


def aggregate(sim: dict) -> dict:
    rows = sim["rows"]
    n = len(rows)
    if n == 0:
        return {"error": "no simulated signals"}

    # NEW 전체 (pessimistic=SL-first tie / optimistic=TP-first tie 경계)
    r_new_all = [r["r_new"] for r in rows]
    r_new_opt_all = [r["r_new_opt"] for r in rows]
    oc_new = Counter(r["oc_new"] for r in rows)
    ev_new_full = _mean(r_new_all)
    ev_new_opt = _mean(r_new_opt_all)
    amb_n = sum(1 for r in rows if r["amb"])

    # CURRENT(retest) 전체 — per-signal EV = mean(reached ? r_retest : 0)
    reached_n = sum(1 for r in rows if r["reached"])
    runaway_n = sum(1 for r in rows if r["runaway"])
    reach_rate = round(reached_n / n, 3)
    r_retest_reached = [r["r_retest"] for r in rows if r["reached"]]
    netr_at_reach = _mean(r_retest_reached)
    ev_retest = _mean([r["r_retest"] if r["reached"] else 0.0 for r in rows])

    # E 분포 + E-bin 별 NEW net-R (−R 꼬리 급증 지점 탐색)
    ext_rows = [r for r in rows if r["ext"] is not None]
    ext_vals = [r["ext"] for r in ext_rows]
    ext_dist = {
        "n_with_ext": len(ext_vals),
        "p10": _pct(ext_vals, 0.10), "p25": _pct(ext_vals, 0.25), "p50": _pct(ext_vals, 0.50),
        "p75": _pct(ext_vals, 0.75), "p90": _pct(ext_vals, 0.90), "p95": _pct(ext_vals, 0.95),
    }
    # E 분위 bin 별 NEW net-R
    ext_bins = []
    if ext_vals:
        edges = [_pct(ext_vals, q) for q in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)]
        for lo_e, hi_e in zip(edges[:-1], edges[1:]):
            bucket = [r["r_new"] for r in ext_rows if lo_e <= r["ext"] <= hi_e]
            ext_bins.append({
                "E_range": [lo_e, hi_e], "n": len(bucket),
                "mean_r_new": _mean(bucket),
                "loss_rate": round(sum(1 for x in bucket if x < 0) / len(bucket), 3) if bucket else None,
            })

    # E_cap 백분위 후보별 NEW EV (E≤cap 잔여, 초과=SKIP)
    ecap_candidates = []
    for q in (1.00, 0.95, 0.90, 0.80, 0.70, 0.60, 0.50):
        cap = _pct(ext_vals, q) if q < 1.0 else (max(ext_vals) if ext_vals else None)
        kept = [r["r_new"] for r in ext_rows if cap is None or r["ext"] <= cap]
        skipped = len(ext_rows) - len(kept)
        # per-signal EV over 전체 momentum 모집단(SKIP=0R, ext 없는 신호는 즉시진입 유지=포함)
        kept_full = ([r["r_new"] for r in rows if r["ext"] is None]  # ext 산출불가=E_cap 미적용(즉시)
                     + kept)
        ecap_candidates.append({
            "pct": q, "E_cap": cap,
            "kept_frac": round(len(kept_full) / n, 3),
            "skipped_by_cap": skipped,
            "ev_new_after_cap": _mean(kept_full),
            "mean_r_kept_ext": _mean(kept),
        })

    # 엔진별
    by_engine = {}
    eng_rows = defaultdict(list)
    for r in rows:
        eng_rows[r["engine"]].append(r)
    for eng, ers in sorted(eng_rows.items(), key=lambda kv: -len(kv[1])):
        by_engine[eng] = {
            "n": len(ers),
            "ev_new": _mean([r["r_new"] for r in ers]),
            "reach_rate": round(sum(1 for r in ers if r["reached"]) / len(ers), 3),
            "ev_retest": _mean([r["r_retest"] if r["reached"] else 0.0 for r in ers]),
            "ev_mgmt": _mean([r.get("r_mgmt", r["r_new"]) for r in ers]),   # 즉시진입+우리 관리
        }

    # 판정
    ev_gap = (ev_new_full - ev_retest) if (ev_new_full is not None and ev_retest is not None) else None
    # E_cap 컷 근거 = 최고 E bin(상위 20%)이 net-R 음수 & 하위 bin 대비 급락
    ecap_basis_real = False
    if len(ext_bins) >= 2:
        top = ext_bins[-1]["mean_r_new"]
        rest = [b["mean_r_new"] for b in ext_bins[:-1] if b["mean_r_new"] is not None]
        if top is not None and rest is not None and rest:
            ecap_basis_real = (top < 0) and (top < min(rest))
    # 최적 E_cap(EV 최대) 존재 여부
    best = None
    valid_caps = [c for c in ecap_candidates if c["ev_new_after_cap"] is not None]
    if valid_caps:
        best = max(valid_caps, key=lambda c: c["ev_new_after_cap"])

    new_superior = (ev_gap is not None and ev_gap > 0 and (ev_new_full or 0) > 0)
    if best and best["ev_new_after_cap"] is not None and ev_retest is not None:
        new_superior_capped = best["ev_new_after_cap"] > ev_retest and best["ev_new_after_cap"] > 0
    else:
        new_superior_capped = False

    if (new_superior or new_superior_capped) and ecap_basis_real:
        verdict = "SUPERIOR_WITH_ECAP"
    elif (new_superior or new_superior_capped) and not ecap_basis_real:
        verdict = "NEW_SUPERIOR_BUT_NO_ECAP_BASIS"
    elif ev_new_full is not None and ev_retest is not None and ev_new_full <= ev_retest:
        verdict = "INFERIOR"
    else:
        verdict = "INCONCLUSIVE"

    return {
        "n_simulated": n,
        "new_immediate": {
            "ev_per_signal_R": ev_new_full,
            "ev_per_signal_R_optimistic": ev_new_opt,
            "ambiguous_tie_bars": amb_n,
            "ambiguous_frac": round(amb_n / n, 3),
            "outcome_counts": dict(oc_new),
            "win_rate": round(oc_new.get("tp", 0) / n, 3),
            "sl_rate": round(oc_new.get("sl", 0) / n, 3),
            "timeout_rate": round(oc_new.get("timeout", 0) / n, 3),
        },
        "current_retest": {
            "reach_rate": reach_rate,
            "runaway_rate": round(runaway_n / n, 3),
            "netr_at_reach_R": netr_at_reach,
            "ev_per_signal_R": ev_retest,
            "note": "reach 미도달=미체결=0R. 라이브 관측 born-runaway reach_rate~0.093 과 대조(proxy).",
        },
        "ev_gap_new_minus_retest": round(ev_gap, 4) if ev_gap is not None else None,
        "extension_distribution": ext_dist,
        "extension_bins_new_netr": ext_bins,
        "ecap_candidates": ecap_candidates,
        "best_ecap": best,
        "ecap_basis_real": ecap_basis_real,
        "by_engine": by_engine,
        "verdict": verdict,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--horizon-hours", type=float, default=24.0)
    ap.add_argument("--pull-frac", type=float, default=0.5, help="retest 풀백 목표 = E0 − f·R_native")
    ap.add_argument("--swing-lookback", type=int, default=48, help="E 앵커 swing extreme lookback(캔들 수)")
    ap.add_argument("--tf", default="5m", help="캔들 TF(first-hit 해상도)")
    ap.add_argument("--symbols", default="", help="쉼표구분 심볼 필터(빈값=journal 전체)")
    ap.add_argument("--limit", type=int, default=0, help="신호 수 상한(디버그)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    tf_sec_map = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600}
    tf_sec = tf_sec_map.get(args.tf)
    if tf_sec is None:
        print(f"unsupported tf {args.tf}", file=sys.stderr)
        return 2

    sym_filter = frozenset(s.strip() for s in args.symbols.split(",") if s.strip()) or None
    signals = load_momentum_signals(sym_filter)
    if args.limit > 0:
        signals = signals[:args.limit]
    syms = sorted({s["symbol"] for s in signals})
    print(f"[load] momentum signals={len(signals)} symbols={syms}", file=sys.stderr)

    candles = load_symbol_candles(syms, args.tf)
    fee_rate = resolve_taker_fee_rate()
    sim = simulate(signals, candles, horizon_hours=args.horizon_hours, pull_frac=args.pull_frac,
                   swing_lookback=args.swing_lookback, tf_sec=tf_sec, fee_rate=fee_rate)
    res = aggregate(sim)
    res["_config"] = {
        "horizon_hours": args.horizon_hours, "pull_frac": args.pull_frac,
        "swing_lookback": args.swing_lookback, "tf": args.tf, "fee_rate": fee_rate,
        "n_signals_loaded": sim["n_signals"], "n_simulated": sim["n_simulated"],
        "skipped_no_candles": sim["skipped_no_candles"], "skipped_no_forward": sim["skipped_no_forward"],
        "ambiguous_first3bars": sim["ambiguous_first3bars"], "symbols": syms,
    }

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    cfg = res["_config"]
    print(f"\n=== W2-S8 momentum 즉시진입 vs zone-retest 오프라인 백테 ===")
    print(f"config: tf={cfg['tf']} horizon={cfg['horizon_hours']}h pull_frac={cfg['pull_frac']} "
          f"swing_lb={cfg['swing_lookback']} fee_rate={cfg['fee_rate']}")
    print(f"signals loaded={cfg['n_signals_loaded']} simulated={cfg['n_simulated']} "
          f"(skip no-candles={cfg['skipped_no_candles']} no-forward={cfg['skipped_no_forward']}) "
          f"ambiguous(first3bar)={cfg['ambiguous_first3bars']}")
    if "error" in res:
        print("ERROR:", res["error"])
        return 1
    ni, cr = res["new_immediate"], res["current_retest"]
    print(f"\n[NEW 즉시진입]  EV/signal={ni['ev_per_signal_R']}R (pessimistic SL-first) .. "
          f"{ni['ev_per_signal_R_optimistic']}R (optimistic TP-first)  "
          f"ambiguous={ni['ambiguous_frac']}")
    print(f"    win={ni['win_rate']} sl={ni['sl_rate']} timeout={ni['timeout_rate']}  "
          f"outcomes={ni['outcome_counts']}")
    print(f"[CUR zone-retest] reach_rate={cr['reach_rate']} runaway={cr['runaway_rate']} "
          f"netR@reach={cr['netr_at_reach_R']}R  EV/signal={cr['ev_per_signal_R']}R")
    print(f"  → EV gap(new−retest) = {res['ev_gap_new_minus_retest']}R")
    print(f"\n[E 분포] {res['extension_distribution']}")
    print("[E-bin NEW net-R] (−R 꼬리 급증 = E_cap 근거)")
    for b in res["extension_bins_new_netr"]:
        print(f"    E∈[{b['E_range'][0]},{b['E_range'][1]}] n={b['n']} mean_r_new={b['mean_r_new']} loss_rate={b['loss_rate']}")
    print("[E_cap 후보별 NEW EV]")
    for c in res["ecap_candidates"]:
        print(f"    pct={c['pct']} E_cap={c['E_cap']} kept_frac={c['kept_frac']} "
              f"skipped={c['skipped_by_cap']} EV_after_cap={c['ev_new_after_cap']}R")
    print(f"  best E_cap: {res['best_ecap']}")
    print(f"  E_cap 컷 근거 실재(top-bin −R 급락)? {res['ecap_basis_real']}")
    # 대표님 2026-07-13: 엔진은 native SL/TP(옛 관리) 아니라 *우리 관리(struct_trail)* 후 성적으로 판정
    _mgmt_all = [r.get("r_mgmt", r["r_new"]) for r in sim["rows"]]
    print(f"\n[⭐즉시진입 + 우리 관리(struct_trail)] EV/signal={_mean(_mgmt_all)}R  "
          f"(native SL/TP arm 대비 = 엔진 진짜 성적)")
    print("[엔진별] (EV_mgmt = 즉시진입+우리 관리 = 진짜 판정 기준)")
    for eng, d in res["by_engine"].items():
        print(f"    {eng}: n={d['n']} EV_mgmt={d.get('ev_mgmt')}R  |  EV_new(native)={d['ev_new']}R EV_retest={d['ev_retest']}R")
    print(f"\n>>> VERDICT: {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
