#!/usr/bin/env python3
"""scripts/quarantine_report.py — IMP-322 (검수 #8) 격리 포지션 관측 (read-only).

목적: `position_reconstructor` 가 학습에서 **격리(quarantine)** 한 포지션을 reason × symbol ×
engine 으로 집계해 **데이터 품질**을 가시화한다. clean cohort(cohort_performance_report,
IMP-314)의 짝 — "학습에 들어간 것" 외에 "왜 빠졌나"를 본다.

배경(IMP-312 P4 감사 #8): reconstruct 가 under/over-close·orphan·nonpositive 를 reason 별로
격리하지만 reason/engine/symbol 로 surface 하는 소비자가 없어, 어떤 엔진·심볼이 write-side
불일치를 만드는지 관측 불가였다. 본 리포트는 그 사각을 메운다(IMP-307 step3 관측모드의 짝).

⚠️ review-only — 주문/리스크/학습/.env 무변경. reconstruct 결과를 읽어 join·집계만.
격리 자체는 reconstruct(SSOT)의 보수적 제외("추측 말고 격리")이며 본 리포트는 그 사유를 셀 뿐이다.

사용:
  python3 scripts/quarantine_report.py            # 텍스트 요약
  python3 scripts/quarantine_report.py --json      # 기계판독
  python3 scripts/quarantine_report.py --detail     # 격리 포지션 1건씩 나열
롤백: 실행 안 하면 됨(상태 변경 0).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

os.chdir(str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.learn.review.position_reconstructor import reconstruct_positions  # noqa: E402
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)

_DEFAULT_LOG_PATH = os.environ.get(
    "CRYPTO_TRADE_LOG_PATH", str(Settings.trade_log_path)
)


def _load(path: str) -> list:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def _is_close_side(t: dict) -> bool:
    d, s = t.get("direction"), t.get("side")
    return (d == "LONG" and s == "SELL") or (d == "SHORT" and s == "BUY")


def build_report(trades: list) -> Dict[str, Any]:
    res = reconstruct_positions(trades)
    openers_by_id = {t.get("id"): t for t in trades if t.get("id")}
    closers_by_pair: Dict[Any, List[dict]] = defaultdict(list)
    for t in trades:
        if _is_close_side(t) and t.get("pair_id") is not None:
            closers_by_pair[t.get("pair_id")].append(t)

    by_reason: Dict[str, int] = defaultdict(int)
    by_reason_symbol: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    by_reason_engine: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    detail: List[dict] = []

    for q in res.quarantined:
        reason = str(q.get("reason") or "?")
        oid = q.get("opener_id")
        opener = openers_by_id.get(oid)
        if opener is not None:
            symbol = str(opener.get("symbol") or "?")
            engine = str(opener.get("signal") or opener.get("signal_engine") or "?")
        else:
            # orphan_closer_no_opener: opener_id 는 미존재 opener 의 pair_id → closer 에서 해석.
            cs = closers_by_pair.get(oid, [])
            c0 = cs[0] if cs else {}
            symbol = str(c0.get("symbol") or "?")
            engine = str(c0.get("signal") or "?")
        by_reason[reason] += 1
        by_reason_symbol[reason][symbol] += 1
        by_reason_engine[reason][engine] += 1
        # fill 비율(mismatch reason 만): closed/opener
        fill_ratio = None
        oq, cq = q.get("opener_qty"), q.get("closed_qty")
        if isinstance(oq, (int, float)) and oq and isinstance(cq, (int, float)):
            fill_ratio = round(float(cq) / float(oq), 4)
        detail.append({
            "opener_id": oid, "reason": reason, "symbol": symbol, "engine": engine,
            "fill_ratio": fill_ratio,
        })

    n_clean = len(res.positions)
    n_quar = len(res.quarantined)
    return {
        "schema": "quarantine_report_v1",
        "read_only": True,
        "n_clean": n_clean,
        "n_quarantined": n_quar,
        "quarantine_rate_pct": round(n_quar / (n_clean + n_quar) * 100.0, 2) if (n_clean + n_quar) else 0.0,
        "by_reason": dict(by_reason),
        "by_reason_symbol": {r: dict(s) for r, s in by_reason_symbol.items()},
        "by_reason_engine": {r: dict(e) for r, e in by_reason_engine.items()},
        "detail": detail,
    }


def _format_text(rep: Dict[str, Any], *, detail: bool) -> str:
    lines = ["=" * 70,
             "격리 포지션 관측 리포트 (SSOT reconstruct · read-only)",
             "=" * 70,
             f"clean: {rep['n_clean']}  |  quarantined: {rep['n_quarantined']}  "
             f"(격리율 {rep['quarantine_rate_pct']}%)", ""]
    if not rep["by_reason"]:
        lines.append("격리 0건 — 데이터 정합 양호.")
        return "\n".join(lines)
    lines.append("reason 별:")
    for r in sorted(rep["by_reason"], key=lambda k: -rep["by_reason"][k]):
        lines.append(f"  {r}: {rep['by_reason'][r]}")
        eng = rep["by_reason_engine"].get(r, {})
        sym = rep["by_reason_symbol"].get(r, {})
        if eng:
            lines.append(f"      engine: {dict(sorted(eng.items(), key=lambda x: -x[1]))}")
        if sym:
            lines.append(f"      symbol: {dict(sorted(sym.items(), key=lambda x: -x[1]))}")
    if detail:
        lines.append("")
        lines.append("detail:")
        for d in rep["detail"]:
            fr = f" fill={d['fill_ratio']}" if d["fill_ratio"] is not None else ""
            lines.append(f"  {d['reason']:28} {d['symbol']:10} {d['engine']:20}{fr}  ({d['opener_id']})")
    lines.append("")
    lines.append("ℹ️ 격리는 reconstruct(SSOT)의 보수적 제외(추측 말고 격리). write-side producer 추적=#7.")
    return "\n".join(lines)


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="격리 포지션 관측 (read-only)")
    ap.add_argument("--log-path", default=_DEFAULT_LOG_PATH)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--detail", action="store_true", help="격리 포지션 1건씩 나열")
    args = ap.parse_args(argv)
    trades = _load(args.log_path)
    if not trades:
        print(f"trade_log 비어있음/로드 실패: {args.log_path}", file=sys.stderr)
        return 1
    rep = build_report(trades)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
    else:
        print(_format_text(rep, detail=args.detail))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
