#!/usr/bin/env python3
"""scripts/cohort_performance_report.py — IMP-314 cohort 성과 관측 리포트 (read-only).

목적
----
trade_log.json 의 청산 포지션을 **프로젝트 SSOT** `position_reconstructor.reconstruct_positions`
(opener당 1포지션 병합 · over/under-close 격리 · `r_multiple_net`=fee반영 학습신호) 로 재집계해
cohort(trade_style × sl_basis, 또는 engine)별 **net-R 성과 · exit 분포 · TP 도달률**을 보여준다.

왜 이 스크립트인가 (2026-06-03 자가정정)
----------------------------------------
이전 BNB 분석에서 close-row 를 pair_id 로 hand-join + **gross** r_multiple 로 더해
"scalp/structural sumR +3.44 순익" 이라 오판했다. 실제 SSOT net-R 은 −0.34(break-even).
오류 3종: ①partial close 이중카운트 ②gross(수수료 미반영) ③under-close 미격리.
→ 본 리포트는 그 교훈을 도구로 박제한다: **cohort 성과는 항상 reconstruct_positions 의
net-R 로만** 본다. hand-join gross 금지.

⚠️ review-only 진단 — 주문/리스크/.env/학습 가중치 무변경. 정책 입력이 아니다.
net-R 95%CI 가 0 을 포함하거나 n 이 작으면 geometry 튜닝 근거로 불충분 → 본 리포트는
"변경 지시" 가 아니라 "충분성 게이트가 달린 측정" 이다. 충분히 쌓인 뒤 데이터로 결정한다.

사용
----
  python3 scripts/cohort_performance_report.py                 # trade_style × sl_basis
  python3 scripts/cohort_performance_report.py --by engine     # 엔진별
  python3 scripts/cohort_performance_report.py --style scalp    # 특정 trade_style 만
  python3 scripts/cohort_performance_report.py --json
  python3 scripts/cohort_performance_report.py --since 2026-06-01

롤백: 실행 안 하면 됨(상태 변경 0).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

os.chdir(str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.learn.review.position_reconstructor import reconstruct_positions  # noqa: E402
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)

_DEFAULT_LOG_PATH = os.environ.get(
    "CRYPTO_TRADE_LOG_PATH", str(Settings.trade_log_path)
)
_CI_Z = 1.96  # 95% normal-approx


def _load_records(path: str) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def _tp_reach(entry: Optional[float], tp: Optional[float], mfe_pct: Optional[float]) -> Optional[bool]:
    """MFE(방향보정 우호이동 %)가 TP 거리(% of entry) 이상이면 도달.

    데이터 부족(entry/tp/mfe None 또는 entry<=0) 시 None(분모 제외).
    주의: MFE 는 monitor 샘플 기반이라 틱단위 intrabar 터치를 100% 증명하진 않는다(근사).
    """
    if entry is None or tp is None or mfe_pct is None or entry <= 0:
        return None
    tp_dist_pct = abs(tp - entry) / entry * 100.0
    return mfe_pct >= tp_dist_pct


def build_cohorts(trades: list[dict], *, group_by: str, style_filter: Optional[str], since: Optional[str], venue: Optional[str] = None) -> dict:
    """SSOT 재집계 → cohort 통계. group_by: 'style_basis' | 'engine'.

    venue: paper | binance_virtual (None=전체). enforce 임계 검증은 venue=paper(mainnet-price,
    가짜SL 없음)만 신뢰 — testnet net-R/SL 은 가격스파이크 가짜SL 로 오염([[feedback_backtest_vs_testnet]]).
    """
    res = reconstruct_positions(trades, venue=venue)
    openers = {t.get("id"): t for t in trades}
    by_id = {t.get("id"): t for t in trades}

    cohorts: dict[Any, dict] = defaultdict(lambda: {
        "n": 0, "wins": 0, "net_r": [],
        "exit": defaultdict(int),
        "tp1_reach": 0, "tp1_obs": 0, "tp2_reach": 0, "tp2_obs": 0,
    })
    skipped_no_opener = 0

    for p in res.positions:
        op = openers.get(p.opener_id)
        if op is None:
            skipped_no_opener += 1
            continue
        if since and str(p.open_ts) < since:
            continue
        style = str(op.get("trade_style") or "?")
        if style_filter and style != style_filter:
            continue
        basis = str(op.get("sl_basis") or "none")
        engine = str(op.get("signal") or p.signal or "?")
        if group_by == "engine":
            key = engine
        elif group_by == "style_basis":
            key = (style, basis)
        elif group_by == "exit_vol_state":
            # AB-0027 D6: 청산시점 vol_state 는 **close 레코드**(final_close)에만 있다 — opener 가 아님.
            # D6 청산게이트(chandelier/partial/maxhold) enforce 방향 검증용. opener 의 entry-time
            # vol_state(--by vol_state)와 분리 측정. 미기록 close(관측 OFF 기간)는 "?" 버킷.
            key = str(by_id.get(p.final_close_id, {}).get("exit_vol_state") or "?")
        else:
            # 임의 opener 필드 (volatility_zone / vol_state / regime …). D5/D8 enforce 검증용.
            key = str(op.get(group_by) or "?")

        c = cohorts[key]
        c["n"] += 1
        if p.outcome == "win":
            c["wins"] += 1
        if p.r_multiple_net is not None:
            c["net_r"].append(float(p.r_multiple_net))

        fc = by_id.get(p.final_close_id, {})
        c["exit"][str(fc.get("exit_reason") or "?")] += 1

        entry = _num(op.get("price"))
        mfes = [_num(by_id.get(cid, {}).get("mfe_pct")) for cid in p.closer_ids]
        mfes = [m for m in mfes if m is not None]
        mfe = max(mfes) if mfes else None
        r1 = _tp_reach(entry, _num(op.get("tp1")), mfe)
        r2 = _tp_reach(entry, _num(op.get("tp2")), mfe)
        if r1 is not None:
            c["tp1_obs"] += 1
            c["tp1_reach"] += int(r1)
        if r2 is not None:
            c["tp2_obs"] += 1
            c["tp2_reach"] += int(r2)

    return {
        "n_clean": len(res.positions),
        "n_quarantined": len(res.quarantined),
        "quarantine_reasons": _count_reasons(res.quarantined),
        "skipped_no_opener": skipped_no_opener,
        "cohorts": {_key_str(k): _finalize(v) for k, v in cohorts.items()},
    }


def _count_reasons(quarantined: list[dict]) -> dict:
    d: dict[str, int] = defaultdict(int)
    for q in quarantined:
        d[str(q.get("reason") or "?")] += 1
    return dict(d)


def _key_str(k: Any) -> str:
    if isinstance(k, tuple):
        return "/".join(k)
    return str(k)


def _finalize(c: dict) -> dict:
    net = c["net_r"]
    n_net = len(net)
    mean = statistics.mean(net) if net else None
    std = statistics.stdev(net) if n_net >= 2 else (0.0 if n_net == 1 else None)
    ci_lo = ci_hi = None
    ci_straddles_zero = None
    if mean is not None and std is not None and n_net >= 2:
        se = std / math.sqrt(n_net)
        ci_lo = mean - _CI_Z * se
        ci_hi = mean + _CI_Z * se
        ci_straddles_zero = (ci_lo < 0.0 < ci_hi)
    return {
        "n": c["n"],
        "win_rate_pct": round(c["wins"] / c["n"] * 100.0, 1) if c["n"] else 0.0,
        "n_net_r": n_net,
        "mean_net_r": round(mean, 4) if mean is not None else None,
        "sum_net_r": round(sum(net), 4) if net else 0.0,
        "std_net_r": round(std, 4) if std is not None else None,
        "ci95_lo": round(ci_lo, 4) if ci_lo is not None else None,
        "ci95_hi": round(ci_hi, 4) if ci_hi is not None else None,
        "ci_straddles_zero": ci_straddles_zero,
        "exit_dist": dict(c["exit"]),
        "tp1_reach": f"{c['tp1_reach']}/{c['tp1_obs']}",
        "tp2_reach": f"{c['tp2_reach']}/{c['tp2_obs']}",
    }


def _format_text(report: dict, group_by: str) -> str:
    lines = []
    lines.append("=" * 78)
    lines.append("Cohort 성과 리포트 (SSOT reconstruct_positions · net-R · read-only)")
    lines.append("=" * 78)
    lines.append(
        f"clean closed: {report['n_clean']}  |  quarantined: {report['n_quarantined']} "
        f"{report['quarantine_reasons']}"
    )
    if report["skipped_no_opener"]:
        lines.append(f"⚠ skipped_no_opener: {report['skipped_no_opener']}")
    lines.append("")
    grp = {"engine": "engine", "style_basis": "trade_style/sl_basis"}.get(group_by, group_by)
    lines.append(f"{grp:28} {'n':>3} {'WR%':>5} {'meanR':>7} {'sumR':>7} {'95%CI':>17} {'TP1':>6} {'TP2':>6}")
    lines.append("-" * 90)
    for key in sorted(report["cohorts"]):
        c = report["cohorts"][key]
        ci = "—"
        if c["ci95_lo"] is not None:
            flag = "*" if c["ci_straddles_zero"] else " "
            ci = f"[{c['ci95_lo']:+.2f},{c['ci95_hi']:+.2f}]{flag}"
        mean = f"{c['mean_net_r']:+.3f}" if c["mean_net_r"] is not None else "—"
        lines.append(
            f"{key:28} {c['n']:>3} {c['win_rate_pct']:>5.0f} {mean:>7} "
            f"{c['sum_net_r']:>+7.2f} {ci:>17} {c['tp1_reach']:>6} {c['tp2_reach']:>6}"
        )
    lines.append("-" * 90)
    lines.append("* = 95%CI 가 0 을 포함 → net-R 이 break-even 과 통계적으로 구별 불가(geometry 튜닝 근거 불충분).")
    lines.append("TP1/TP2 = MFE 가 TP 거리 도달한 포지션 수 / 관측 수 (monitor 샘플 근사).")
    lines.append("")
    lines.append("exit_reason 분포:")
    for key in sorted(report["cohorts"]):
        c = report["cohorts"][key]
        if c["exit_dist"]:
            lines.append(f"  {key}: {c['exit_dist']}")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Cohort 성과 리포트 (read-only, SSOT net-R)")
    ap.add_argument("--log-path", default=_DEFAULT_LOG_PATH)
    ap.add_argument("--by", choices=["style_basis", "engine", "volatility_zone",
                                     "vol_state", "exit_vol_state", "regime"],
                    default="style_basis",
                    help="그룹 기준 (style_basis | engine | volatility_zone | vol_state | "
                         "exit_vol_state | regime). vol_state(진입시점)=D5/AB-0031 진입게이트, "
                         "exit_vol_state(청산시점, close 레코드)=D6 청산게이트, regime=D8 enforce 검증용.")
    ap.add_argument("--style", default=None, help="특정 trade_style 만 (예: scalp)")
    ap.add_argument("--since", default=None, help="open_ts ISO prefix 필터 (예: 2026-06-01)")
    ap.add_argument("--venue", default=None,
                    help="paper | binance_virtual (미지정=전체). enforce 검증은 paper(클린)만 신뢰")
    ap.add_argument("--json", action="store_true", help="기계판독 JSON 출력")
    args = ap.parse_args(argv)

    trades = _load_records(args.log_path)
    if not trades:
        print(f"trade_log 비어있음 또는 로드 실패: {args.log_path}", file=sys.stderr)
        return 1

    report = build_cohorts(trades, group_by=args.by, style_filter=args.style,
                           since=args.since, venue=args.venue)
    report["venue_filter"] = args.venue or "ALL"
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print(_format_text(report, args.by))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
