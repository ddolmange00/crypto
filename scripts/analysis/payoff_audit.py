#!/usr/bin/env python3
"""payoff 감사 — 승자-런/패자-컷 비대칭을 실측으로 재측정 (read-only, 봇 저장소 직독).

2026-07-23 신설. "익절 작고 손실 큼"(payoff<1)의 근본을 매번 ad-hoc 쿼리가 아니라 한 커맨드로
재측정하려고 굳힌다. 오늘(clock churn·MR hold-to-target·divergence) 수정의 payoff 효과는
post-fix 청산 표본이 쌓여야 확인 가능하므로 ``--since`` 로 그 시점 이후만 잘라 본다.

측정 3축 (전부 봇 자기기록 인용 + 산술만 — 재판정 0):
  1) fills(net_r) → 승률·평균 익절/손실 R·payoff(avg win/|avg loss|)·EV/fill.
  2) exit_reviews(봇 markout 자기복기) → verdict/regret_kind 분포 + "청산 후 남긴 R"(markout_peak−실현).
  3) regret(premature_stop/missed_runner) 를 죽인 청산기(situation/action) per-position.

사용:
  python3 scripts/analysis/payoff_audit.py                     # 전체
  python3 scripts/analysis/payoff_audit.py --since 2026-07-22T18:00   # post-fix 만
  python3 scripts/analysis/payoff_audit.py --data-dir data/auto_trade_runtime
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics as st
from collections import Counter, defaultdict
from pathlib import Path


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)


def _mean(xs):
    return st.mean(xs) if xs else 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data/auto_trade_runtime")
    ap.add_argument("--since", default=None, help="ISO 시각 하한 (observed_at/closed_at > since)")
    args = ap.parse_args()
    dd = Path(args.data_dir)
    runtime, learning = dd / "runtime.sqlite3", dd / "learning.sqlite3"
    since = args.since
    scope = f" (since {since})" if since else " (전체)"

    # ── 1) fills net_r → payoff ──────────────────────────────────────────────
    print(f"\n═══ payoff 감사{scope} ═══\n\n[1] 실현 손익 (shadow_account_fills.net_r)")
    if not runtime.exists():
        print("  runtime.sqlite3 없음")
        return 1
    con = _ro(runtime)
    q = "SELECT action, net_r FROM shadow_account_fills WHERE net_r IS NOT NULL"
    params: tuple = ()
    if since:
        q += " AND observed_at > ?"
        params = (since,)
    rows = list(con.execute(q, params))
    rs = [float(a) for _, a in rows]
    wins, losses = [x for x in rs if x > 0], [x for x in rs if x < 0]
    n = len(rs)
    print(f"  청산 fill: {n}  |  승 {len(wins)} / 패 {len(losses)}  |  승률 {100*len(wins)/n:.0f}%" if n else "  표본 0")
    if wins:
        print(f"  평균 익절 {_mean(wins):+.3f}R (최대 {max(wins):+.2f})")
    if losses:
        print(f"  평균 손실 {_mean(losses):+.3f}R (최악 {min(losses):+.2f})")
    if wins and losses:
        pf = _mean(wins) / abs(_mean(losses))
        print(f"  ★ payoff {pf:.2f} (>1 필요) · EV/fill {_mean(rs):+.4f}R · 손익비×승률 판정: "
              f"{'양(+)' if _mean(rs) > 0 else '음(−) — 잃는 중'}")
    byact: dict[str, list] = defaultdict(list)
    for a, r in rows:
        byact[a].append(float(r))
    print("  청산 action별 (승자 자르나/패자 태우나):")
    for a, xs in sorted(byact.items(), key=lambda x: -len(x[1])):
        w = sum(1 for x in xs if x > 0)
        print(f"    {a:14s} n={len(xs):3d} 평균{_mean(xs):+.3f}R 승{w}/패{len(xs)-w}")
    con.close()

    # ── 2) exit_reviews → 봇 자기복기 + 남긴 R ────────────────────────────────
    print("\n[2] 봇 자기복기 (exit_reviews · markout)")
    if not learning.exists():
        print("  learning.sqlite3 없음")
        return 0
    con = _ro(learning)
    cols = [c[1] for c in con.execute("PRAGMA table_info(exit_reviews)")]
    q = "SELECT * FROM exit_reviews"
    params = ()
    if since:
        q += " WHERE closed_at > ?"
        params = (since,)
    revs = [dict(zip(cols, r)) for r in con.execute(q, params)]
    print(f"  복기 {len(revs)}건")
    if revs:
        print(f"  verdict: {dict(Counter(str(d.get('verdict')) for d in revs))}")
        print(f"  regret_kind: {dict(Counter(str(d.get('regret_kind')) for d in revs))}")
        left = []
        for d in revs:
            rr = d.get("realized_net_r")
            mp = (json.loads(d.get("payload_json") or "{}") or {}).get("markout_peak_r")
            if rr is not None and mp is not None:
                left.append(float(mp) - float(rr))
        if left:
            print(f"  ★ 트레이드당 남긴 R(markout_peak−실현) 평균 {_mean(left):+.3f}R  (승자를 얼마나 일찍 놓았나)")

        # ── 3) regret 을 죽인 청산기 ─────────────────────────────────────────
        regret_pids = {d["position_id"]: d["regret_kind"] for d in revs
                       if d.get("regret_kind") in ("premature_stop", "missed_runner")}
        if regret_pids:
            print(f"\n[3] 승자를 죽인 청산기 (regret {len(regret_pids)}건 → 마지막 full_exit situation)")
            killer: Counter = Counter()
            for pid, rk in regret_pids.items():
                last = None
                for (rj,) in con.execute(
                    "SELECT record_json FROM manage_decisions WHERE position_id=? ORDER BY seq", (pid,)
                ):
                    e = json.loads(rj)
                    if e.get("action") in ("full_exit", "exit_only") or e.get("directive_full_close"):
                        last = (e.get("situation"), e.get("action"))
                killer[(rk, *(last or ("?", "partial_only")))] += 1
            for k, v in killer.most_common():
                print(f"    {v}x  {k}")
    con.close()
    print("\n(하드선 후보: structural_invalidation intra-bar false-break → 종가확인. "
          "post-fix 표본에서 여전히 top이면 착수.)\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
