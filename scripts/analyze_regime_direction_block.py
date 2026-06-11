#!/usr/bin/env python3
"""B1 키스톤 분석 — regime 이 방향을 HARD-BLOCK 하는 빈도/맥락 (100% 숏의 코드근본 측정).

confluence.py:300-305 가 REGIME_BEAR→block_long / REGIME_BULL→block_short 으로 방향을 강제하고
(`regime_direction_block` 로그), 이게 모든 zone/approach 게이트 *상류*라 ~100% 숏을 제조한다. 본
분석기는 그 차단의 규모(어느 regime 서 어느 방향을 몇 번 죽이나)를 정량화한다.

⚠️ 이 분석기는 "차단된 롱이 +EV 였나"를 직접 join 하지 못한다(차단된 롱은 진입 안 됨=outcome 없음).
그 EV-누수 근거는 별도다: support_bounce_study(지지 롱 하락장도 +0.315% +EV). 본 분석기는 차단의
**빈도·비대칭**(롱차단 ≫ 숏차단 = 숏편중 구조)을 확정 → demote(soft prior) 의 데이터 발판.

Read-only(로그 grep). Rollback: 실행 중단. 행동 무변경.
Usage: python3 scripts/analyze_regime_direction_block.py [--logs '/tmp/cryptobot.log*'] [--json]
"""
from __future__ import annotations

import argparse
import glob
import json
import re
from collections import Counter

_PAT = re.compile(
    r"regime_direction_block symbol=(\S+) regime=(\S+) conf=(\S+) suppressed=(\S+)"
)


def analyze(log_globs):
    files = []
    for g in log_globs:
        files.extend(sorted(glob.glob(g)))
    raw = 0
    by_suppressed = Counter()      # long / short
    by_regime_side = Counter()     # (regime, suppressed)
    by_symbol_side = Counter()     # (symbol, suppressed)
    seen = set()                   # per-scan 중복 제거(동일 symbol·regime·conf·side 연속 반복)
    unique = 0
    for f in files:
        try:
            fh = open(f, errors="ignore")
        except OSError:
            continue
        with fh:
            prev = None
            for line in fh:
                m = _PAT.search(line)
                if not m:
                    continue
                raw += 1
                sym, regime, conf, side = m.groups()
                key = (sym, regime, conf, side)
                if key == prev:          # 연속 동일(같은 scan 반복) skip
                    continue
                prev = key
                unique += 1
                by_suppressed[side] += 1
                by_regime_side[f"{regime}|{side}"] += 1
                by_symbol_side[f"{sym}|{side}"] += 1
    long_blk = by_suppressed.get("long", 0)
    short_blk = by_suppressed.get("short", 0)
    asym = (round(long_blk / short_blk, 2) if short_blk else (float("inf") if long_blk else None))
    return {
        "files": files,
        "raw_lines": raw,
        "unique_blocks": unique,
        "by_suppressed": dict(by_suppressed),
        "long_block_vs_short_block_ratio": asym,
        "by_regime_side": dict(by_regime_side.most_common()),
        "by_symbol_side": dict(by_symbol_side.most_common(20)),
        "verdict": (
            f"롱차단 {long_blk} vs 숏차단 {short_blk} (ratio {asym}) — "
            + ("롱차단 ≫ 숏차단 = regime 이 숏편중 구조적 제조. support-long 하락장 +EV(+0.315%)"
               " 대비 EV 누수 의심 → demote(soft prior) 데이터 발판."
               if (long_blk > short_blk) else
               "차단 대칭/숏우세 — 추가 관측 필요")
            if unique else "데이터 없음 — 봇 가동(regime_direction_block 로그) 누적 대기"
        ),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--logs", default="/tmp/cryptobot.log*", help="glob(s) (space-separated)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    res = analyze(args.logs.split())
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"regime direction-block: unique {res['unique_blocks']} (raw lines {res['raw_lines']}, "
          f"files {len(res['files'])})")
    print(f"  by suppressed side: {res['by_suppressed']}  "
          f"(long/short block ratio: {res['long_block_vs_short_block_ratio']})")
    print(f"  by regime|side: {res['by_regime_side']}")
    print(f"  by symbol|side (top): {res['by_symbol_side']}")
    print(f"  → {res['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
