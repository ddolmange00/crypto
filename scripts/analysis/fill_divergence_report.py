#!/usr/bin/env python3
"""scripts/fill_divergence_report.py — IMP-310 체결-트리거 괴리 리포트 (read-only).

목적
----
TP/SL 트리거 결정가(public Binance Futures mark)와 실제 체결가(demo/testnet avgPrice)의
괴리(`fill_vs_trigger_bps`)를 trade_log close 레코드에서 집계해 **오염의 크기/빈도/편향**을
정직하게 보여준다. (2026-06-02 06:48 root-cause 보고서의 S1: testnet 체결 artifact 가
realized PnL·R·학습 데이터를 오염.)

⚠️ review-only 진단 — 주문/리스크/.env/학습 가중치 무변경. 정책 입력이 아니다.
괴리가 testnet artifact 인지 실 slippage 인지는 미증명 → 본 리포트는 "제외/가드"가 아니라
"측정·가시화" 단계. 충분히 쌓인 뒤 가드 여부를 데이터로 결정한다.

사용
----
  python3 scripts/fill_divergence_report.py            # 텍스트 요약
  python3 scripts/fill_divergence_report.py --json     # 기계판독 JSON
  python3 scripts/fill_divergence_report.py --flag-bps 10 --since 2026-06-02

롤백: 실행 안 하면 됨(상태 변경 0).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
from collections import defaultdict
from typing import Any, Optional

import sys  # noqa: E402
from pathlib import Path  # noqa: E402

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)

_DEFAULT_LOG_PATH = os.environ.get(
    "CRYPTO_TRADE_LOG_PATH", str(Settings.trade_log_path)
)
# dashboard SSOT(_is_crypto_closer) 와 동일 close 집합 — orphan_auto_close 포함(분모 정직성).
_CLOSE_NOTES = {"partial_close", "full_close", "orphan_auto_close"}
_BPS_BUCKETS = (2.0, 5.0, 8.0, 10.0, 15.0, 20.0, 30.0)


def _load_records(path: str) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def _is_close(rec: dict) -> bool:
    note = str(rec.get("note") or "").lower()
    return note in _CLOSE_NOTES or bool(rec.get("exit_reason"))


def _f(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None  # NaN/Inf 거부 (통계 오염 방지)


def build_report(
    path: str = _DEFAULT_LOG_PATH,
    *,
    flag_bps: float = 10.0,
    since: Optional[str] = None,
) -> dict:
    records = _load_records(path)
    closes = [r for r in records if isinstance(r, dict) and _is_close(r)]
    if since:
        closes = [r for r in closes if str(r.get("ts", "")) >= since]

    with_bps = [r for r in closes if _f(r.get("fill_vs_trigger_bps")) is not None]
    coverage = {
        "close_records": len(closes),
        "with_fill_vs_trigger_bps": len(with_bps),
        "missing": len(closes) - len(with_bps),
        "coverage_pct": round(100.0 * len(with_bps) / len(closes), 1) if closes else 0.0,
        "note": (
            "필드는 2026-06-01 신설 → 그 이전 close 는 미보유(소급 불가). "
            "신규 close 의 coverage 가 100% 로 수렴해야 측정 완전. "
            "분모 = full_close/partial_close/orphan_auto_close (dashboard SSOT 일치). "
            "orphan_auto_close 는 trigger 미전달 → 미보유로 정직 집계(IMP-310 defer 추적)."
        ),
    }

    signed = [_f(r["fill_vs_trigger_bps"]) for r in with_bps]
    signed = [v for v in signed if v is not None]
    absbps = [abs(v) for v in signed]

    dist: dict[str, Any] = {}
    buckets: dict[str, Any] = {}
    flagged: list[dict] = []
    by_exit: dict[str, dict] = {}
    by_engine: dict[str, dict] = {}
    by_symbol: dict[str, dict] = {}

    if absbps:
        dist = {
            "n": len(absbps),
            "abs_min": round(min(absbps), 3),
            "abs_median": round(statistics.median(absbps), 3),
            "abs_mean": round(statistics.mean(absbps), 3),
            "abs_max": round(max(absbps), 3),
            "signed_mean": round(statistics.mean(signed), 3),
            "signed_mean_note": "부호 = fill/trigger - 1 (양수 = 체결가가 트리거보다 높음)",
        }
        for thr in _BPS_BUCKETS:
            n = sum(1 for b in absbps if b > thr)
            buckets[f">{thr:g}bps"] = {"n": n, "pct": round(100.0 * n / len(absbps), 1)}

        # 그룹 집계 helper
        def _agg(key_fn) -> dict[str, dict]:
            acc: dict[str, list[float]] = defaultdict(list)
            for r in with_bps:
                v = _f(r.get("fill_vs_trigger_bps"))
                if v is not None:
                    acc[str(key_fn(r))].append(v)
            out = {}
            for k, vals in acc.items():
                a = [abs(x) for x in vals]
                out[k] = {
                    "n": len(vals),
                    "abs_mean": round(statistics.mean(a), 3),
                    "abs_max": round(max(a), 3),
                    "signed_mean": round(statistics.mean(vals), 3),
                    "n_over_flag": sum(1 for x in a if x > flag_bps),
                }
            return dict(sorted(out.items(), key=lambda kv: kv[1]["abs_mean"], reverse=True))

        by_exit = _agg(lambda r: r.get("exit_reason") or "UNKNOWN")
        by_engine = _agg(lambda r: r.get("signal") or "unknown")
        by_symbol = _agg(lambda r: r.get("symbol") or "?")

        for r in sorted(with_bps, key=lambda x: abs(_f(x.get("fill_vs_trigger_bps")) or 0.0), reverse=True):
            v = _f(r.get("fill_vs_trigger_bps"))
            if v is not None and abs(v) > flag_bps:
                flagged.append({
                    "ts": r.get("ts"),
                    "symbol": r.get("symbol"),
                    "exit_reason": r.get("exit_reason"),
                    "signal": r.get("signal"),
                    "trigger_price": r.get("trigger_price"),
                    "fill_price": r.get("price"),
                    "fill_vs_trigger_bps": round(v, 3),
                })

    return {
        "schema": "fill_divergence_report_v1",
        "read_only": True,
        "imp": "IMP-310",
        "trade_log_path": path,
        "flag_bps": flag_bps,
        "since": since,
        "coverage": coverage,
        "distribution": dist,
        "threshold_buckets": buckets,
        "by_exit_reason": by_exit,
        "by_engine": by_engine,
        "by_symbol": by_symbol,
        "flagged": flagged,
    }


def _print_text(rep: dict) -> None:
    cov = rep["coverage"]
    print("=" * 64)
    print("IMP-310 체결-트리거 괴리 리포트 (read-only)")
    print("=" * 64)
    print(f"trade_log: {rep['trade_log_path']}")
    print(f"flag 임계: |{rep['flag_bps']:g}| bps" + (f"   since={rep['since']}" if rep['since'] else ""))
    print(f"\n[커버리지] close {cov['close_records']}건 중 측정 보유 {cov['with_fill_vs_trigger_bps']}건 "
          f"({cov['coverage_pct']}%), 미보유 {cov['missing']}건")
    print(f"  → {cov['note']}")
    d = rep["distribution"]
    if not d:
        print("\n(측정 보유 close 0건 — 봇이 trigger_price 를 기록한 신규 청산이 쌓이면 표시됨)")
        return
    print(f"\n[분포] n={d['n']}  |bps| min/median/mean/max = "
          f"{d['abs_min']} / {d['abs_median']} / {d['abs_mean']} / {d['abs_max']}")
    print(f"  signed_mean = {d['signed_mean']}  ({d['signed_mean_note']})")
    print("\n[임계 초과]")
    for k, v in rep["threshold_buckets"].items():
        print(f"  {k:>9}: {v['n']:>3}건 ({v['pct']}%)")
    print("\n[exit_reason 별]  (abs_mean 내림차순)")
    for k, v in rep["by_exit_reason"].items():
        print(f"  {k:<22} n={v['n']:>3}  abs_mean={v['abs_mean']:>7}  abs_max={v['abs_max']:>8}  "
              f"signed={v['signed_mean']:>7}  >flag={v['n_over_flag']}")
    print("\n[engine 별]")
    for k, v in rep["by_engine"].items():
        print(f"  {k:<22} n={v['n']:>3}  abs_mean={v['abs_mean']:>7}  abs_max={v['abs_max']:>8}  >flag={v['n_over_flag']}")
    print("\n[symbol 별]")
    for k, v in rep["by_symbol"].items():
        print(f"  {k:<10} n={v['n']:>3}  abs_mean={v['abs_mean']:>7}  abs_max={v['abs_max']:>8}  >flag={v['n_over_flag']}")
    if rep["flagged"]:
        print(f"\n[플래그됨 |bps|>{rep['flag_bps']:g}]  ({len(rep['flagged'])}건)")
        for r in rep["flagged"][:20]:
            print(f"  {r['ts']}  {r['symbol']:<8} {str(r['exit_reason']):<18} "
                  f"trig={r['trigger_price']} fill={r['fill_price']} bps={r['fill_vs_trigger_bps']}")
    print("\n⚠️ review-only — 주문/리스크/.env/학습 무변경. 측정·가시화 단계(제외/가드 아님).")


def main() -> int:
    ap = argparse.ArgumentParser(description="IMP-310 체결-트리거 괴리 리포트 (read-only)")
    ap.add_argument("--json", action="store_true", help="JSON 출력")
    ap.add_argument("--flag-bps", type=float, default=10.0, help="플래그 임계 |bps| (default 10)")
    ap.add_argument("--since", type=str, default=None, help="이 ISO ts 이후 close 만 (예: 2026-06-02)")
    ap.add_argument("--path", type=str, default=_DEFAULT_LOG_PATH, help="trade_log.json 경로")
    args = ap.parse_args()
    rep = build_report(args.path, flag_bps=args.flag_bps, since=args.since)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        _print_text(rep)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
