#!/usr/bin/env python3
"""Analyze macro regime transitions to inform the R4-② hysteresis enforce decision.

macro_regime_provider logs a `macro_regime_transition from=X to=Y raw=Z hyst=Nm reasons=...`
line whenever the EMITTED macro regime label changes. With CRYPTO_MACRO_REGIME_HYSTERESIS_MIN=0
(default/observe), emit==raw, so these lines are the RAW classifier flip timeline.

This tool parses that timeline and SIMULATES what a dwell-time hysteresis (N minutes) WOULD have
done — how many of the raw flips it would suppress — so the enforce flip (set HYSTERESIS_MIN>0)
is an evidence-based decision: only worth enforcing if raw whipsaw is actually frequent and a
dwell meaningfully reduces it WITHOUT masking genuine regime shifts.

It does NOT need net-R outcomes — whipsaw is a measurement-consistency defect (adjacent scans
churning preset/threshold-cell for no real macro change); the evidence is flip frequency + the
dwell-suppression simulation.

Read-only. Rollback: stop running it; it changes no orders/risk/policy/.env.

Usage:
    python3 scripts/analyze_macro_regime_transitions.py [--logs '/tmp/cryptobot.log*'] [--json]
"""
from __future__ import annotations

import argparse
import glob
import json
import re
from collections import Counter
from datetime import datetime

# 2026-06-11 10:00:00 [INFO] trade.observe.macro_regime_provider: macro_regime_transition from=ON to=OFF raw=OFF hyst=0m reasons=...
_PAT = re.compile(
    r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}).*?macro_regime_transition "
    r"from=(\S+) to=(\S+) raw=(\S+) hyst=(\d+)m"
)
_DWELL_WINDOWS_MIN = (15, 30, 60)


def _parse_ts(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _simulate_dwell(timeline, dwell_min):
    """전이 타임라인에 dwell 적용 시 *수용된* 라벨변경 수(나머지=보류). timeline=[(ts, to)].

    timeline[0]=seed(이미 확립된 라벨, 변경 아님 — RegimeStateStore 가 기존 라벨의 started_at
    부터 dwell 을 재는 것과 정합, Codex S2). 이후 라벨변경 중 held 라벨의 시작 이후 dwell 경과한
    것만 수용. dwell_min=0 이면 모든 변경 수용.
    """
    if not timeline:
        return 0
    held_label, held_since = timeline[0][1], timeline[0][0]
    accepted = 0
    for ts, to in timeline[1:]:
        if to == held_label:
            continue                          # held 라벨과 동일(변경 아님)
        if (ts - held_since).total_seconds() >= dwell_min * 60:
            accepted += 1
            held_label, held_since = to, ts
        # else: 보류(held_label 유지 — 다음 항목은 여전히 held 기준)
    return accepted


def analyze(log_globs):
    files = []
    for g in log_globs:
        files.extend(sorted(glob.glob(g)))
    # INIT 포함 전 emit 라벨 타임라인(timeline[0]=seed for dwell). raw_flips = 실제 라벨 *변경* 수.
    timeline = []          # [(ts, to_regime)]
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
                ts_s, _frm, to, _raw, _hyst = m.groups()
                ts = _parse_ts(ts_s)
                if ts is None:
                    continue
                timeline.append((ts, to))
    timeline.sort(key=lambda x: x[0])
    by_to = Counter()
    by_hour = Counter()
    prev = None
    raw_flips = 0
    for ts, to in timeline:
        if prev is not None and to != prev:
            raw_flips += 1
            by_to[to] += 1
            by_hour[ts.hour] += 1
        prev = to
    span_h = ((timeline[-1][0] - timeline[0][0]).total_seconds() / 3600.0) if len(timeline) >= 2 else 0.0
    dwell_sim = {}
    for w in _DWELL_WINDOWS_MIN:
        acc = _simulate_dwell(timeline, w)
        dwell_sim[f"{w}m"] = {
            "accepted_flips": acc,
            "suppressed": raw_flips - acc,
            "suppression_pct": round(100 * (raw_flips - acc) / raw_flips, 1) if raw_flips else 0.0,
        }
    return {
        "files": files,
        "raw_flips": raw_flips,
        "span_hours": round(span_h, 1),
        "raw_flips_per_hour": round(raw_flips / span_h, 2) if span_h > 0 else None,
        "by_to_regime": dict(by_to.most_common()),
        "by_hour": {h: by_hour[h] for h in sorted(by_hour)},
        "dwell_simulation": dwell_sim,
        "enforce_hint": (
            "whipsaw 빈번 + dwell 억제율 높음 → HYSTERESIS_MIN>0 enforce 가치 有 (cohort+Codex 후)"
            if (span_h > 0 and raw_flips / max(span_h, 1e-9) >= 1.0
                and dwell_sim["15m"]["suppression_pct"] >= 30)
            else "raw whipsaw 드묾 또는 dwell 억제 미미 → enforce 가치 낮음(데이터 더 누적/관측 유지)"
        ),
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
    print(f"macro regime RAW flips: {res['raw_flips']}  over {res['span_hours']}h  "
          f"(files: {len(res['files'])})")
    print(f"  flips/hour: {res['raw_flips_per_hour']}")
    print(f"  by to-regime: {res['by_to_regime']}")
    print(f"  by hour: {res['by_hour']}")
    print("  dwell suppression simulation (raw flips a dwell would have held):")
    for w, st in res["dwell_simulation"].items():
        print(f"    {w:4s}: accepted={st['accepted_flips']} suppressed={st['suppressed']} "
              f"({st['suppression_pct']}%)")
    print(f"  → {res['enforce_hint']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
