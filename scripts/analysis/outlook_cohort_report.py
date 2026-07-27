#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Outlook/degree 측정 리포트 (read-only) — S10 이후 '배포됨·효과 미측정' 스택의 판정 재료.

전담팀 캠페인이 저널에 심어둔 측정 키를 실제 숫자로 바꾼다 (3채널 검수가 요구한 측정 전부):

* quant-A  — 컷 0.0 확정 재료: P(conformance >= 0), conformance 분포(십분위), 구 판정자
             (conviction 불리언)와의 **불일치율** (S10 이후 행부터 conviction_delta/n_groups 동봉).
* 소프튼율 — degree-gated 상황(REGIME_TRANSITION·EVENT_WINDOW·ADVERSE·REVERSAL·SECONDARY)의
             situation x action 행렬을 --cutoff 전/후로 분리 (before/after 실측).
* S8 excess — signal_*_excess 발화율·expected 분포 (REVERSAL 4번째 카테고리의 실빈도).
* 폴백 코호트 — chartered(charter_digest 有)인데 outlook 키 無 = no_evidence/compose-fail 규모.
* trough    — runtime.sqlite3 의 conformance_trough 분포 (S11 '한 단계' 정의의 census 재료).

읽기 전용: 어떤 DB 에도 쓰지 않는다 (mode=ro URI). 봇 가동 중 실행 안전 (WAL 읽기).

사용:
    python3 scripts/analysis/outlook_cohort_report.py \
        [--data-dir data/auto_trade_runtime] [--since ISO] [--cutoff ISO]

``--cutoff`` = S10 배포 instant (기본: 커밋 22d8bcb9 의 배포 시각을 대표님이 지정; 미지정이면
before/after 분리 생략). ``--since`` = 관측 시작 하한 (기본: 전체).
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# 게이트 클래스별 분리 (quant S2-4): 세 클래스는 서로 다른 관문으로 소프튼되므로 한 행렬에 섞으면
# degree 스왑 효과에 다른 게이트의 변화가 귀속된다.
GATE_CLASSES = {
    "degree(P2/P3 완화)": ("regime_transition", "event_window_approaching"),
    "degree∧realized(2중)": ("adverse_liquidity_shift", "reversal_evidence"),
    "degree∧conviction(리스크증가)": ("secondary_signal_supports",),
    "time-axis(degree 분리)": ("scenario_expired", "time_budget_exhausted"),
}


def _connect_ro(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _parse_when(value: Optional[str]) -> Optional[datetime]:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise SystemExit(f"--since/--cutoff must be timezone-aware ISO: {value!r}")
    return parsed


def _quantiles(values: list[float], points=(0.1, 0.25, 0.5, 0.75, 0.9)) -> str:
    # nearest-rank(무보간) — 소표본에선 인접 분위가 같은 값으로 붕괴한다 (측정용 근사, grok S3).
    if not values:
        return "n=0"
    ordered = sorted(values)
    n = len(ordered)
    out = []
    for point in points:
        index = min(n - 1, max(0, math.ceil(point * n) - 1))
        out.append(f"p{int(point * 100)}={ordered[index]:+.3f}")
    return f"n={n} mean={sum(ordered) / n:+.3f} " + " ".join(out)


def load_rows(learning_db: Path, since: Optional[datetime]) -> list[dict]:
    rows: list[dict] = []
    try:
        connection = _connect_ro(learning_db)
    except sqlite3.Error as error:
        raise SystemExit(f"learning DB 판독 불가 (mode=ro — 핫 WAL/복구 상태?): {error}")
    try:
        for row in connection.execute(
            "SELECT observed_at, record_json FROM manage_decisions ORDER BY observed_at"
        ):
            observed = datetime.fromisoformat(row["observed_at"])
            if since is not None and observed < since:
                continue
            payload = json.loads(row["record_json"])
            payload["_observed"] = observed
            rows.append(payload)
    finally:
        connection.close()
    return rows


def report(rows: list[dict], cutoff: Optional[datetime], runtime_db: Path) -> None:
    total = len(rows)
    chartered = [r for r in rows if r.get("charter_digest") is not None]
    composed = [r for r in chartered if r.get("outlook_conformance") is not None]
    fallback = [r for r in chartered if r.get("outlook_conformance") is None]
    print(f"\n== 커버리지 ==")
    print(f"전체 결정 행: {total}")
    print(f"chartered: {len(chartered)}  ({0 if not total else 100 * len(chartered) // total}%)")
    print(
        f"composed(outlook 키 有): {len(composed)}  ·  폴백(chartered인데 키 無 = "
        f"no_evidence/compose-fail): {len(fallback)}"
    )

    conformances = [float(r["outlook_conformance"]) for r in composed]
    positive = sum(1 for value in conformances if value >= 0.0)
    print(f"\n== conformance 분포 (quant-A: 컷 0.0 확정 재료) ==")
    print(f"P(conformance >= 0) = {0 if not conformances else positive / len(conformances):.3f}")
    print(_quantiles(conformances))
    exactly_zero = sum(1 for value in conformances if value == 0.0)
    print(f"conformance == 0.0 정확히: {exactly_zero}건 (measured-0 축 조합 빈도)")

    by_regime: dict[str, list[float]] = defaultdict(list)
    for r in composed:
        by_regime[str(r.get("cell_regime"))].append(float(r["outlook_conformance"]))
    print("\ncell_regime 별:")
    for regime, values in sorted(by_regime.items()):
        pos = sum(1 for v in values if v >= 0.0)
        print(f"  {regime:>12}: P(>=0)={pos / len(values):.3f}  {_quantiles(values, (0.25, 0.5, 0.75))}")

    with_conviction = [r for r in composed if r.get("conviction_n_groups") is not None]
    print(f"\n== 판정자 불일치율 (S10 measurement 키 동봉 행 = {len(with_conviction)}건) ==")
    if with_conviction:
        disagreements = 0
        old_true_new_false = 0
        old_false_new_true = 0
        for r in with_conviction:
            old_permits = (
                int(r["conviction_n_groups"]) > 0
                and r.get("conviction_delta") is not None
                and float(r["conviction_delta"]) >= 0.0
            )
            new_permits = float(r["outlook_conformance"]) >= 0.0
            if old_permits != new_permits:
                disagreements += 1
                if old_permits:
                    old_true_new_false += 1
                else:
                    old_false_new_true += 1
        print(f"불일치율 = {disagreements / len(with_conviction):.3f}")
        print("  (라벨 주의: risk-increase alternate는 degree ∧ conviction 병행이라"
              " '구 차단·신 허용'이 실효 허가 집합을 과대 표현할 수 있음 — 컷 재료로만)")
        print(f"  구 허용·신 차단(더 보수): {old_true_new_false}  ·  구 차단·신 허용(더 완화): {old_false_new_true}")
    else:
        print("  (키 동봉 행 0 — S10-측정 배포 이후 표본 축적 대기)")

    print(f"\n== 게이트 클래스별 상황 x action (소프튼율 before/after) ==")
    def bucket(rows_subset: list[dict], label: str) -> None:
        for gate_class, situations in GATE_CLASSES.items():
            matrix: Counter = Counter()
            for r in rows_subset:
                situation = r.get("situation")
                if situation in situations:
                    matrix[(situation, r.get("action"))] += 1
            print(f"  [{label} · {gate_class}] ({sum(matrix.values())}건)")
            for (situation, action), count in sorted(matrix.items()):
                print(f"    {situation:>26} -> {action:<16} {count}")

    if cutoff is not None:
        bucket([r for r in rows if r["_observed"] < cutoff], f"cutoff 이전")
        bucket([r for r in rows if r["_observed"] >= cutoff], f"cutoff 이후")
    else:
        bucket(rows, "전체 (--cutoff 미지정)")

    print(f"\n== S8 signal excess (REVERSAL 4번째 카테고리 실빈도) ==")
    judged = [r for r in rows if r.get("signal_opposite_excess") is not None]
    if judged:
        fired = sum(1 for r in judged if r["signal_opposite_excess"] is True)
        same_judged = [r for r in rows if r.get("signal_same_excess") is not None]
        same_fired = sum(1 for r in same_judged if r["signal_same_excess"] is True)
        print(f"opposite 판정 행 {len(judged)} · excess True {fired} ({fired / len(judged):.3%})")
        print(f"same 판정 행 {len(same_judged)} · excess True {same_fired}")
        print("expected_opposite " + _quantiles([float(r["signal_opposite_expected"]) for r in judged], (0.25, 0.5, 0.75)))
    else:
        print("  (판정 행 0 — zero-rate/crumb abstain 지배 여부는 λ̂ 셀 축적 후)")

    print(
        "\n== conformance_trough — 현재 OPEN 포지션 스냅샷 "
        "(청산 시 행 삭제 · --since/--cutoff 비적용, grok S3 고지 · S11 census 재료) =="
    )
    try:
        connection = _connect_ro(runtime_db)
        try:
            troughs = [
                float(row[0])
                for row in connection.execute(
                    "SELECT conformance_trough FROM shadow_account_positions "
                    "WHERE conformance_trough IS NOT NULL"
                )
            ]
        finally:
            connection.close()
        print(_quantiles(troughs, (0.1, 0.5, 0.9)))
    except sqlite3.Error as error:
        print(f"  (runtime DB 판독 불가: {error})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", default="data/auto_trade_runtime")
    parser.add_argument("--since", default=None, help="관측 하한 (tz-aware ISO)")
    parser.add_argument("--cutoff", default=None, help="S10 배포 instant (tz-aware ISO) — before/after 분리")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    learning_db = data_dir / "learning.sqlite3"
    runtime_db = data_dir / "runtime.sqlite3"
    if not learning_db.exists():
        raise SystemExit(f"learning DB 미발견: {learning_db}")

    since = _parse_when(args.since)
    cutoff = _parse_when(args.cutoff)
    rows = load_rows(learning_db, since)
    generated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(f"outlook cohort report · generated {generated} · rows {len(rows)}")
    report(rows, cutoff, runtime_db)


if __name__ == "__main__":
    main()
