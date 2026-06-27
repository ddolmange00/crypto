#!/usr/bin/env python3
"""IMP-356: MFE-path 궤적 + 청산 trade_log join → cohort 분포 분석.

IMP-357~360 enforce 임계(MFE_R 분포·R-도달률·giveback·TIME_STOP·회복률)를 **데이터로**
결정하기 위한 read-only 도구. 주문/리스크/학습 무변경 — 표시만.

join 설계 (2026-06-05 보강):
- 궤적(reports/mfe_path.jsonl)은 **pair_id** + 시계열 current_r 을 가진다.
- 청산 trade_log(data/trade_log.json) close-row 는 decision_id=None 이지만 **pair_id** 가 채워짐
  → join 키 = pair_id (구버전은 decision_id 로 join 해 전부 미스 → cohort 가 ?|? 로 비었음).
- zone/exit_reason/mfe_pct/mae_pct = close-row(pair_id) 에서.
- **net_r = reconstruct_positions SSOT 의 r_multiple_net**(fee 반영). close-row 의 r_multiple 은
  gross(수수료 미반영) → cohort 성과로 쓰면 부호가 뒤집힐 수 있어 금지([[feedback_cohort_stats_use_reconstructor]]).
  CleanPosition.opener_id → trade_log opener 행 → pair_id 로 궤적과 연결.

산출:
- MFE_R(궤적 max current_r) P50/P25 + reach_rate(0.25/0.33/0.5/1.0R 도달률) — IMP-357/358
- giveback_R(peak 후 최대 되돌림) + giveback_fraction P50/P75 — IMP-359
- age bucket(<0.25/<0.5/<0.75/≥0.75)별 current_r 분포 — IMP-360
- time_stop_rate, net_r_mean(reconstructor), n, low_sample(n<10)

표본 적으면(per-cohort n<10) 신뢰 경고 — 추측 임계 박기 금지(0-A).

사용: python3 scripts/analyze_mfe_path.py [--venue paper] [--min-n 10]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
PATH_JSONL = Settings.mfe_path_log_path
TRADE_LOG = Settings.trade_log_path

R_LEVELS = (0.25, 0.33, 0.5, 1.0)
AGE_BUCKETS = (0.25, 0.5, 0.75)  # <0.25 / <0.5 / <0.75 / ≥0.75


def _load_jsonl(p: Path) -> list:
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _percentile(values, q: float):
    """선형 보간(type-7) 분위수 — round 뱅커스라운딩 편향 제거 (Codex S3)."""
    if not values:
        return None
    s = sorted(values)
    n = len(s)
    if n == 1:
        return s[0]
    idx = (n - 1) * q
    lo = int(idx)
    frac = idx - lo
    if lo + 1 < n:
        return round(s[lo] + frac * (s[lo + 1] - s[lo]), 4)
    return s[lo]


def _mean(values):
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), 4) if vals else None


def _giveback(series: list) -> tuple:
    """ts 순 current_r 리스트에서 (max_giveback_R, giveback_fraction).

    favorable(+R) peak 도달 후 되돌림만 집계 — IMP-359 giveback 의 정의(이익을 얼마나
    반납했나)에 맞춘다. Codex S2: running_peak>0 일 때만 drawdown 누적(favorable 영역 전
    음수 손실 변동을 giveback 으로 오집계 방지). global peak<=0(한 번도 +R 미도달)이면
    giveback 무의미 → (None, None). 점 1개 이하도 (None, None). fraction = 되돌림/global peak.
    """
    crs = [c for c in series if c is not None]
    if len(crs) < 2:
        return None, None
    peak_global = max(crs)
    if peak_global <= 0:
        return None, None  # favorable 영역 미도달 — giveback 정의 불가
    running_peak = crs[0]
    max_giveback = 0.0
    for c in crs:
        if c > running_peak:
            running_peak = c
        if running_peak > 0:  # favorable peak 이후의 되돌림만
            max_giveback = max(max_giveback, running_peak - c)
    frac = round(max_giveback / peak_global, 4)
    return round(max_giveback, 4), frac


def _age_bucket_label(age) -> str:
    if age is None:
        return "?"
    for b in AGE_BUCKETS:
        if age < b:
            return f"<{b}"
    return ">=0.75"


def _venue_match(t: dict, venue: str | None) -> bool:
    if not venue:
        return True
    mode = t.get("mode")
    if mode == venue:
        return True
    # legacy 미태그(mode=None) = binance_virtual 로 간주
    return venue == "binance_virtual" and mode is None


def analyze(
    venue: str | None = None,
    min_n: int = 10,
    *,
    path_jsonl: Path | None = None,
    trade_log: Path | None = None,
) -> dict:
    pts = _load_jsonl(path_jsonl or PATH_JSONL)
    _tl = trade_log or TRADE_LOG
    from engine.learn.review.trade_log_reader import load_raw_trades
    trades = load_raw_trades(_tl)
    if isinstance(trades, dict):
        trades = trades.get("trades", [])

    # ── 1. 궤적: pair_id 별 시계열(ts 순) — style 포함(Codex S1: entry/final 구분) ─
    traj: dict = defaultdict(list)   # pid -> [(ts, current_r, age, tp1_hit, ts_due, style)]
    meta_by_pair: dict = {}
    for r in pts:
        pid = r.get("pair_id") or r.get("decision_id") or ""
        if not pid:
            continue
        traj[pid].append((
            r.get("ts") or "", r.get("current_r"), r.get("age_fraction"),
            bool(r.get("tp1_hit")), bool(r.get("time_stop_due")),
            r.get("trade_style") or "?",
        ))
        meta_by_pair[pid] = {
            "signal_engine": r.get("signal_engine") or "?",
            "side": r.get("side") or "?",
        }

    # ── 2. net_r SSOT (reconstruct_positions) ─────────────────────────
    # mfe_path 의 "pair_id" 필드값 == opener 행의 id == CleanPosition.opener_id (셋 다 동일
    # 식별자 — close-row 의 pair_id 컬럼과는 다름). 따라서 cp.opener_id 를 직접 join 키로 쓴다.
    clean_by_pair: dict = {}
    recon_err = None
    try:
        from engine.learn.review.position_reconstructor import reconstruct_positions
        recon = reconstruct_positions(trades, venue=venue)
        for cp in recon.positions:
            oid = getattr(cp, "opener_id", "") or ""
            if oid:
                clean_by_pair[oid] = cp
    except Exception as exc:  # noqa: BLE001 — reconstructor 실패 시 net_r 만 None(분석 계속)
        recon_err = str(exc)

    # ── 3. close-row by pair_id (zone/exit/mfe_pct/mae_pct) ────────────
    close_by_pair: dict = {}
    for t in trades:
        if not isinstance(t, dict) or not _venue_match(t, venue):
            continue
        pid = t.get("pair_id") or ""
        if pid and t.get("exit_reason"):
            close_by_pair[pid] = t  # 동일 pair 다수면 최종 청산행으로 덮임(파일 시간순 가정)

    # ── 4. cohort 조립 (Codex S2: CLOSED only — 미청산 궤적은 분포 오염) ──
    cohorts: dict = defaultdict(list)
    joined = 0
    open_paths = 0
    for pid, points in traj.items():
        points.sort(key=lambda x: x[0])  # ts 순
        cp = clean_by_pair.get(pid)
        cl = close_by_pair.get(pid)
        # closed cohort = reconstructor 확정 청산(cp)만. 미청산(cp None)은 진단 분리 →
        # MFE/reach/giveback/time-stop 분포를 미완성 path 가 오염하지 않게.
        if cp is None:
            open_paths += 1
            continue
        joined += 1
        crs = [cr for _, cr, _, _, _, _ in points if cr is not None]
        mfe_r = max(crs) if crs else None
        gb_r, gb_frac = _giveback(crs)
        zone = (cl or {}).get("volatility_zone") or "?"
        regime = getattr(cp, "regime", None) or (cl or {}).get("regime") or "?"
        net_r = getattr(cp, "r_multiple_net", None)
        meta = meta_by_pair.get(pid, {})
        # Codex S1: entry/final style 구분 — cohort key 는 entry_style(진입 분석 목적).
        styles = [s for _, _, _, _, _, s in points if s and s != "?"]
        entry_style = styles[0] if styles else "?"
        final_style = styles[-1] if styles else "?"
        # Codex S2: 포지션 내 age bucket 별 1값(마지막 current_r) → position 당 1 표본
        # (모든 point 집계 시 오래/자주 기록된 포지션이 회복률 p50 지배 방지).
        pos_age: dict = {}
        for _, cr, age, _, _, _ in points:
            if cr is not None and age is not None:
                pos_age[_age_bucket_label(age)] = cr
        key = (meta.get("signal_engine", "?"), entry_style, regime, zone)
        cohorts[key].append({
            "mfe_r": mfe_r,
            "giveback_r": gb_r,
            "giveback_frac": gb_frac,
            "net_r": net_r,
            "exit": (cl or {}).get("exit_reason"),
            "final_style": final_style,
            "style_changed": entry_style != final_style,
            "pos_age": pos_age,
        })

    # ── 5. summary ────────────────────────────────────────────────────
    summary = {}
    engine_n: dict = defaultdict(int)
    for key, rows in sorted(cohorts.items()):
        engine_n[key[0]] += len(rows)
        mfes = [r["mfe_r"] for r in rows if r["mfe_r"] is not None]
        gbs = [r["giveback_r"] for r in rows if r["giveback_r"] is not None]
        gfracs = [r["giveback_frac"] for r in rows if r["giveback_frac"] is not None]
        n = len(rows)
        reach = {
            lvl: (round(sum(1 for m in mfes if m >= lvl) / len(mfes), 3) if mfes else None)
            for lvl in R_LEVELS
        }
        ts_n = sum(1 for r in rows if r["exit"] == "TIME_STOP")
        net_rs = [r["net_r"] for r in rows if r["net_r"] is not None]
        # Codex S2: position 당 1값으로 age bucket 집계 (point 집계 아님)
        age_dist: dict = defaultdict(list)
        for r in rows:
            for b, cr in r["pos_age"].items():
                age_dist[b].append(cr)
        age_summary = {
            b: {"position_n": len(v), "current_r_p50": _percentile(v, 0.5)}
            for b, v in sorted(age_dist.items())
        }
        summary["|".join(map(str, key))] = {
            "n": n,
            "style_changed_n": sum(1 for r in rows if r["style_changed"]),
            "mfe_r_p50": _percentile(mfes, 0.5),
            "mfe_r_p25": _percentile(mfes, 0.25),
            "reach_rate": {str(k): v for k, v in reach.items()},
            "giveback_r_p50": _percentile(gbs, 0.5),
            "giveback_r_p75": _percentile(gbs, 0.75),
            "giveback_frac_p50": _percentile(gfracs, 0.5),
            "time_stop_rate": round(ts_n / n, 3) if n else None,
            "net_r_mean": _mean(net_rs),
            "net_r_n": len(net_rs),
            "age_buckets": age_summary,
            "low_sample": n < min_n,
        }
    # Codex S1: enforce 게이트 = cohort n≥min_n AND 그 engine 총 n≥min_n (계층). default min_n=30.
    enforce_ready = bool(summary) and all(
        (not v["low_sample"]) and engine_n[k.split("|", 1)[0]] >= min_n
        for k, v in summary.items()
    )
    return {
        "cohorts": summary,
        "engine_n": dict(engine_n),
        "total_decisions": len(traj),
        "closed_joined": joined,
        "open_paths": open_paths,
        "total_path_points": len(pts),
        "reconstructor_error": recon_err,
        "min_n": min_n,
        "enforce_ready": enforce_ready,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--venue", default=None, help="paper | binance_virtual (미지정=전체)")
    ap.add_argument("--min-n", type=int, default=30,
                    help="enforce 게이트 표본 임계 (default 30 — 설계 요구 30~50)")
    args = ap.parse_args()
    result = analyze(args.venue, min_n=args.min_n)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["total_path_points"] == 0:
        print("\n⚠️  mfe_path.jsonl 비어있음 — MFE path observer는 기본 ON입니다. 봇 가동·보유 후 누적 상태를 확인하세요.")
        return
    print(
        f"\n📊 궤적 {result['total_decisions']}개 / closed join {result['closed_joined']}개 "
        f"/ open(미청산) {result['open_paths']}개 / path points {result['total_path_points']}"
    )
    print(f"   engine별 표본: {result['engine_n']}")
    if result["reconstructor_error"]:
        print(f"⚠️  reconstructor 실패(net_r=None): {result['reconstructor_error']}")
    low = [k for k, v in result["cohorts"].items() if v["low_sample"]]
    if result["enforce_ready"]:
        print(f"✅ enforce 게이트 통과(cohort+engine n≥{result['min_n']}) — 임계 결정 가능.")
    else:
        print(
            f"⚠️  표본 부족(cohort n<{result['min_n']} {len(low)}/{len(result['cohorts'])}개, "
            f"또는 engine 총 n<{result['min_n']}) — enforce 보류(추측 박기 금지)."
        )


if __name__ == "__main__":
    main()
