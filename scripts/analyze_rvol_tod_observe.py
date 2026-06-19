#!/usr/bin/env python3
"""Analyze rvol_tod observe-mode logs to inform the D3 enforce decision (R2).

The rvol_tod provider (engine/observe/analysis/rvol_tod_provider.py) runs in observe mode
(`CRYPTO_RVOL_TOD_ENABLED=1`, `CRYPTO_RVOL_TOD_ENFORCE` unset). In observe it logs a
`rvol_tod_observe` line ONLY when the time-of-day (tod) baseline and the flat avg20
baseline would produce a DIFFERENT volume-gate decision for one of the breakout
engines (DonchianVolumeBreakout, SessionRangeBreakout, VolatilityContraction).

This tool parses those lines across the bot logs and characterizes WHAT enforce would
change — direction (tod stricter vs looser), magnitude, per-engine, and per-UTC-hour
distribution — so the enforce flip is an evidence-based decision, not a guess.

It does NOT link to trade outcomes: the gate engines fill too rarely in the paper
venue to build an n>=30 net-R cohort (DonchianVolumeBreakout ~25, SessionRange ~8,
mostly binance_virtual). So the enforce case rests on the STRUCTURAL argument
(AB-0027: BTC/ETH intraday volume seasonality 4.6x busiest/quietest hour — flat avg20
is a measurably biased breakout baseline) plus this behavior characterization.

Read-only. Rollback: stop running it; it changes no orders/risk/policy/.env.

Usage:
    python3 scripts/analyze_rvol_tod_observe.py [--logs '/tmp/cryptobot.log*'] [--json]
"""
from __future__ import annotations

import argparse
import glob
import json
import re
from collections import Counter

_PAT = re.compile(
    r"rvol_tod_observe engine=(\S+) symbol=(\S+) bucket=\((\d+), '(\w+)'\) "
    r"avg20=([\d.]+) tod=([\d.]+) sample=(\d+) last=([\d.]+) mult=([\d.]+) "
    r"would_block_avg=(\w+) would_block_tod=(\w+)"
)


def analyze(log_globs):
    n = 0
    raw_lines = 0
    by_engine = Counter()
    by_hour = Counter()
    stricter_by_hour = Counter()
    looser_by_hour = Counter()
    tod_stricter = 0  # tod blocks where avg20 allows (kills weak breakout)
    tod_looser = 0    # tod allows where avg20 blocks (frees real breakout)
    sample_lt30 = 0
    ratio_sum = 0.0
    ratio_n = 0
    # Codex S2 (2026-06-11): observe 라인은 같은 마감봉을 scan 주기마다 반복 로깅한다(avg20/tod/last/
    # mult 모두 봉 내 상수 → 동일 라인). raw line 카운트는 unique decision state 를 ~50x 과대계상해
    # "looser 76%·13k events" 처럼 행동영향을 과장한다. 동일 groups 튜플을 1회만 세어 unique 봉-상태로
    # dedup(같은 봉 재스캔 collapse, 다른 봉=다른 avg20/tod/last 는 보존). enforce 판정 evidence 정확화.
    seen = set()
    files = []
    for g in log_globs:
        files.extend(sorted(glob.glob(g)))
    for f in files:
        try:
            fh = open(f, errors="ignore")
        except OSError:
            continue
        with fh:
            for line in fh:
                m = _PAT.search(line)
                if not m:
                    continue
                raw_lines += 1
                groups = m.groups()
                if groups in seen:
                    continue          # per-scan 중복 봉 = 1회만 카운트
                seen.add(groups)
                n += 1
                eng, _sym, hour, _wd, avg20, tod, sample, _last, _mult, wba, wbt = groups
                hour = int(hour)
                avg20 = float(avg20)
                tod = float(tod)
                sample = int(sample)
                wba = wba == "True"
                wbt = wbt == "True"
                by_engine[eng] += 1
                by_hour[hour] += 1
                if sample < 30:
                    sample_lt30 += 1
                if avg20 > 0:
                    ratio_sum += tod / avg20
                    ratio_n += 1
                if wbt and not wba:
                    tod_stricter += 1
                    stricter_by_hour[hour] += 1
                elif not wbt and wba:
                    tod_looser += 1
                    looser_by_hour[hour] += 1
    return {
        "files": files,
        "raw_lines": raw_lines,            # per-scan 중복 포함(과대) — 참고용
        "total_events": n,                  # unique 봉-상태(dedup) = enforce 판정 기준
        "dedup_ratio": round(raw_lines / n, 1) if n else None,
        "tod_avg20_mean_ratio": (ratio_sum / ratio_n) if ratio_n else None,
        "thin_tod_baseline_sample_lt30": sample_lt30,
        "tod_stricter": tod_stricter,
        "tod_looser": tod_looser,
        "by_engine": dict(by_engine.most_common()),
        "stricter_by_hour": {h: stricter_by_hour[h] for h in sorted(stricter_by_hour)},
        "looser_by_hour": {h: looser_by_hour[h] for h in sorted(looser_by_hour)},
        # Enforce-readiness verdict: structural evidence only (no outcome cohort).
        "enforce_outcome_validated": False,
        "enforce_outcome_blocker": "gate engines fill too rarely in paper venue for n>=30 net-R cohort",
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--logs", default="/tmp/cryptobot.log*", help="glob(s) for bot logs (space-separated)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    res = analyze(args.logs.split())
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"rvol_tod observe UNIQUE bar-states: {res['total_events']}  "
          f"(raw lines {res['raw_lines']}, dedup {res['dedup_ratio']}x; files: {len(res['files'])})")
    r = res["tod_avg20_mean_ratio"]
    print(f"tod/avg20 mean ratio: {r:.2f}" if r else "tod/avg20 mean ratio: n/a")
    print(f"thin tod baseline (sample<30): {res['thin_tod_baseline_sample_lt30']}")
    n = res["total_events"] or 1
    print(f"tod STRICTER (kills weak breakout): {res['tod_stricter']} ({100*res['tod_stricter']//n}%)")
    print(f"tod LOOSER  (frees real breakout):  {res['tod_looser']} ({100*res['tod_looser']//n}%)")
    print("by engine:", res["by_engine"])
    print("stricter_by_hour:", res["stricter_by_hour"])
    print("looser_by_hour:", res["looser_by_hour"])
    print(f"enforce outcome-validated: {res['enforce_outcome_validated']} ({res['enforce_outcome_blocker']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
