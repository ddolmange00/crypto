#!/usr/bin/env python3
"""포획률 분해 리포트 — "벌 수 있었던 것 중 얼마를 챙겼나"를 축별로 쪼갠다.

대표님 2026-07-26: "수익이라도 저 수수료 때문에 손실이면 너무 익절을 빨리한다는 뜻 아니야?"
그 질문의 답을 매번 손으로 SQL 짜지 않고 한 줄로 보기 위한 도구다.

포획률은 생산자의 version/basis/coverage/reason 계약을 확인한 값만 집계한다.
역사 capture_ratio는 legacy 진단값으로 분리한다. 실현 net-R(BlendedR)과 MFE(EntryR)는
기준이 다를 수 있으므로 나누거나 빼서 포획률·현금 반납량을 재구성하지 않는다.
구 행의 MFE만 manage_decisions.max_favorable_r 최댓값으로 복원하며 출처를 표시한다.

귀속(어느 무기의 손실인가)도 같은 2단 소스다(P2-D0-c):
  * 청산 시점에 봇이 스스로 박은 ``cell_strategy_id`` / ``cell_regime`` / ``cell_side`` / ``cell_style``
  * 그 키가 없는 구 행은 **불변 진입 주문 사실**(``runtime.sqlite3`` 의 ``execution_order_facts`` ×
    ``effect_outbox.action='entry'``)에서 재구성한다. ``scenarios`` 는 쓰지 않는다 — Layer-0 reaper 가
    지워서 실측 0/108 이었다(같은 시점 진입 주문 사실은 108/108 생존).

READ-ONLY. 라이브 봇과 동시 실행해도 안전하다(sqlite ``mode=ro``).
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import statistics as st
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

_AUTO_TRADE_SRC = Path(__file__).resolve().parents[2] / "00_auto_trade" / "src"
if str(_AUTO_TRADE_SRC) not in sys.path:
    sys.path.insert(0, str(_AUTO_TRADE_SRC))
from auto_trade.research.learn.attribution import CASH_CAPTURE_KEYS, validate_cash_capture_v2
from auto_trade.research.learn.exit_review import ExitReviewConflict, read_reviews_with_cash_capture

_DEFAULT_DB = Path("data/auto_trade_runtime/learning.sqlite3")
_DEFAULT_RUNTIME_DB = Path("data/auto_trade_runtime/runtime.sqlite3")

# 청산 리뷰가 스스로 들고 있는 귀속 축(있으면 그대로 인용, 없으면 아래에서 재구성).
_CELL_KEYS = ("cell_strategy_id", "cell_regime", "cell_side", "cell_style")


def _connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
    con.row_factory = sqlite3.Row
    return con


def entry_cells(con: sqlite3.Connection) -> Dict[str, Tuple[str, str, str, str]]:
    """position_id → 진입 시점 셀 4축. 구 행(귀속 축 없음)을 메우는 사후 재구성.

    봇의 귀속 규칙과 **같은 규칙**이다(learn/exit_review.birth_cell_key): ENTRY 주문 사실만 보고,
    조각들이 하나의 완전한 셀에 합의할 때만 귀속한다(불완전·불일치 = 귀속 포기, 추정 금지). ADD 는
    현재 국면으로 재승인되므로 키가 다를 수 있어 제외한다 — 늦은 ADD 가 손실 주인을 바꾸면 안 된다.
    """
    rows = con.execute(
        """
        SELECT f.scenario_id, f.leg_id, f.symbol, f.position_side,
               f.strategy_id, f.regime, f.style
        FROM execution_order_facts f
        JOIN effect_outbox o ON o.client_order_id = f.client_order_id
        WHERE o.action = 'entry'
        """
    ).fetchall()
    seen: Dict[str, set] = {}
    for r in rows:
        pid = f"{r['scenario_id']}:{r['leg_id']}:{r['symbol']}:{r['position_side']}"
        axes = (r["strategy_id"], r["regime"], r["position_side"], r["style"])
        seen.setdefault(pid, set()).add(axes)
    out: Dict[str, Tuple[str, str, str, str]] = {}
    for pid, keys in seen.items():
        if len(keys) != 1:
            continue  # 진입 조각들이 불일치 → 귀속 포기
        axes = next(iter(keys))
        if any(a is None or not str(a).strip() for a in axes):
            continue  # 불완전 → 귀속 포기
        out[pid] = (
            str(axes[0]).strip(),
            str(axes[1]).strip().lower(),
            str(axes[2]).strip().lower(),
            str(axes[3]).strip().lower(),
        )
    return out


def _reconstructed_peaks(con: sqlite3.Connection) -> Dict[str, float]:
    """position_id → sampled MFE. 비율 산출에는 사용하지 않는 역사 진단값."""
    rows = con.execute(
        "SELECT position_id, MAX(CAST(json_extract(record_json,'$.max_favorable_r') AS REAL)) AS peak "
        "FROM manage_decisions GROUP BY position_id"
    ).fetchall()
    return {r["position_id"]: r["peak"] for r in rows if r["peak"] is not None}


def _finite_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _capture_classification(payload: dict) -> str:
    """Validate the terminal v1 or sampled-book v2 producer contract."""
    version = payload.get("capture_metric_version")
    if version is None:
        return "legacy_unversioned"
    if version == "cash_capture.v2":
        try:
            validate_cash_capture_v2(payload)
        except (ValueError, TypeError):
            return "invalid_contract"
        return payload["capture_status"]
    if version != "cash_capture.v1":
        return "unsupported_version"
    if (
        payload.get("capture_status") != "unavailable"
        or payload.get("capture_basis") != "position_lifecycle_net_cash_quote"
        or payload.get("capture_coverage") not in ("terminal_only", "unavailable")
        or not isinstance(payload.get("capture_reason"), str)
        or not payload["capture_reason"].strip()
        or payload.get("capture_ratio") is not None
        or (payload.get("capture_coverage") == "terminal_only"
            and not _finite_number(payload.get("capture_terminal_net_pnl")))
    ):
        return "invalid_contract"
    return "unavailable"


def _load(
    con: sqlite3.Connection,
    cells: Optional[Dict[str, Tuple[str, str, str, str]]] = None,
    *, capture_overlays: Optional[Dict[str, dict]] = None,
) -> List[dict]:
    peaks = _reconstructed_peaks(con)
    cells = cells or {}
    capture_overlays = capture_overlays or {}
    out: List[dict] = []
    for row in con.execute("SELECT position_id, payload_json FROM exit_reviews"):
        d = json.loads(row["payload_json"])
        realized = d.get("realized_net_r")
        peak = d.get("peak_favorable_r")
        recorded = peak is not None
        if peak is None:
            peak = peaks.get(row["position_id"])
        # Producer-declared null is meaningful; never recreate a mixed-R ratio.
        ratio = None
        legacy_ratio = d.get("capture_ratio") if d.get("capture_metric_version") is None else None
        overlay = capture_overlays.get(row["position_id"])
        if overlay is not None:
            d.update({key: overlay[key] for key in CASH_CAPTURE_KEYS if key in overlay})
        capture_classification = _capture_classification(d)
        if d.get("capture_metric_version") == "cash_capture.v2":
            if overlay is None:
                capture_classification = "visibility_unproven"
            elif capture_classification == "available":
                ratio = d["capture_ratio"]
        cell_recorded = d.get("cell_strategy_id") is not None
        if not cell_recorded:
            axes = cells.get(row["position_id"])
            if axes is not None:
                d.update(dict(zip(_CELL_KEYS, axes)))
        strategy = d.get("cell_strategy_id")
        d.update(
            position_id=row["position_id"],
            realized=realized,
            peak=peak,
            ratio=ratio,
            legacy_ratio=legacy_ratio,
            capture_classification=capture_classification,
            recorded=recorded,
            cell_recorded=cell_recorded,
            strategy=strategy,
            cell=(
                None
                if strategy is None
                else "|".join(str(d.get(k)) for k in _CELL_KEYS)
            ),
        )
        out.append(d)
    return out


def _fmt(value: Optional[float], pct: bool = False, width: int = 7) -> str:
    if value is None:
        return "—".rjust(width)
    return (f"{value*100:.0f}%" if pct else f"{value:+.3f}").rjust(width)


def _bucket_name(value: object) -> str:
    """None = 그 축이 기록되지 않은 행. "None" 이라고 쓰면 값처럼 보이므로 결측으로 표기한다."""
    return "(미기록)" if value is None else str(value)


def _group(
    rows: Sequence[dict], key: str, label: str, min_n: int, name_width: int = 26
) -> None:
    buckets: Dict[str, List[dict]] = {}
    for r in rows:
        if not _finite_number(r["realized"]):
            continue
        buckets.setdefault(_bucket_name(r.get(key)), []).append(r)
    printable = [(k, v) for k, v in buckets.items() if len(v) >= min_n]
    if not printable:
        return
    print(f"\n── {label} ──")
    # 승자 조건부 통계이며, 유효 포획률 표본 수를 승수와 별도로 표시한다.
    print(
        f"  {'구분':{name_width}} {'건수':>4} {'승':>3} {'유효/승':>7} {'승자포획':>8} "
        f"{'평균MFE':>8} {'평균실현':>8} {'합계R':>8}"
    )
    rank = sorted(printable, key=lambda kv: sum(x["realized"] for x in kv[1]))
    for name, items in rank:
        wins = [x for x in items if x["realized"] > 0]
        wr = [x["ratio"] for x in wins if x["ratio"] is not None]
        peaks = [x["peak"] for x in items if x["peak"] is not None]
        print(
            f"  {name[:name_width]:{name_width}} {len(items):>4} {len(wins):>3} "
            f"{str(len(wr)) + '/' + str(len(wins)):>7} "
            f"{_fmt(st.median(wr) if wr else None, pct=True, width=8)} "
            f"{_fmt(st.mean(peaks) if peaks else None, width=8)} "
            f"{_fmt(st.mean([x['realized'] for x in items]), width=8)} "
            f"{_fmt(sum(x['realized'] for x in items), width=8)}"
        )


def _cross(
    rows: Sequence[dict], row_key: str, col_key: str, label: str, min_n: int
) -> None:
    """손실 상위 (행축 × 열축) 조합 표 — "저 청산 사유가 어느 무기에서 나왔나"에 직접 답한다."""
    buckets: Dict[str, List[dict]] = {}
    for r in rows:
        if not _finite_number(r["realized"]):
            continue
        buckets.setdefault(
            f"{_bucket_name(r.get(row_key))} × {_bucket_name(r.get(col_key))}", []
        ).append(r)
    printable = [(k, v) for k, v in buckets.items() if len(v) >= min_n]
    if not printable:
        return
    print(f"\n── {label} ──")
    print(f"  {'조합':58} {'건수':>4} {'승':>3} {'평균MFE':>8} {'합계R':>8}")
    for name, items in sorted(printable, key=lambda kv: sum(x["realized"] for x in kv[1])):
        peaks = [x["peak"] for x in items if x["peak"] is not None]
        print(
            f"  {name[:58]:58} {len(items):>4} "
            f"{len([x for x in items if x['realized'] > 0]):>3} "
            f"{_fmt(st.mean(peaks) if peaks else None, width=8)} "
            f"{_fmt(sum(x['realized'] for x in items), width=8)}"
        )


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="계산 계약별 포획률 및 역사 MFE 진단 리포트")
    ap.add_argument("--db", type=Path, default=_DEFAULT_DB)
    ap.add_argument(
        "--runtime-db",
        type=Path,
        default=_DEFAULT_RUNTIME_DB,
        help="귀속 축 재구성용 실행 저장소(불변 진입 주문 사실). 없으면 재구성 생략",
    )
    ap.add_argument("--min-n", type=int, default=3, help="그룹 표시 최소 표본(기본 3)")
    args = ap.parse_args(argv)

    if not args.db.exists():
        print(f"DB 없음: {args.db}")
        return 1
    con = _connect(args.db)
    cells: Dict[str, Tuple[str, str, str, str]] = {}
    if args.runtime_db.exists():
        cells = entry_cells(_connect(args.runtime_db))
    overlays = {}
    try:
        overlays = {
            row["position_id"]: row for row in read_reviews_with_cash_capture(
                args.db, as_of=datetime.now(timezone.utc))
            if row.get("capture_metric_version") == "cash_capture.v2"
        }
    except (sqlite3.Error, ValueError, KeyError, TypeError, IndexError, ExitReviewConflict) as exc:
        print(f"포획률 보충 원장 읽기 실패: {type(exc).__name__}: {exc}")
    rows = _load(con, cells, capture_overlays=overlays)
    if not rows:
        print("청산 기록 없음")
        return 0

    recorded = sum(1 for r in rows if r["recorded"])
    r_rows = [r for r in rows if _finite_number(r["realized"])]
    wins = [r for r in r_rows if r["realized"] > 0]
    losses = [r for r in r_rows if r["realized"] <= 0]
    win_ratios = [r["ratio"] for r in wins if r["ratio"] is not None]
    gave_back = [r for r in losses if r["peak"] is not None and r["peak"] >= 0.3]

    print("=" * 78)
    reconstructed = sum(1 for r in rows if not r["recorded"] and r["peak"] is not None)
    print(f"포획률 리포트 — 청산 {len(rows)}건")
    print(f"  MFE 출처: 봇 기록 {recorded} · 사후 재구성 {reconstructed} · 미측정 {len(rows)-recorded-reconstructed}")
    print("=" * 78)
    print(f"  총 net-R {sum(r['realized'] for r in r_rows):+.2f}R · 승 {len(wins)} / 패 {len(losses)} · R 유효 {len(r_rows)}/{len(rows)}건")
    legacy_ratios = [r["legacy_ratio"] for r in rows if _finite_number(r["legacy_ratio"])]
    print(f"  검증된 포획률 {sum(r['ratio'] is not None for r in rows)}/{len(rows)}건")
    print("  현금 포획률: 관측 호가 청산 표본과 종결 현금 비교(관측 사이 최대값은 미확인)")
    print(f"  legacy 기록 비율 {len(legacy_ratios)}건 (단위 미검증, 포획률 집계 제외)")
    print("  포획률 계약별 coverage (R 결측 행 포함):")
    contracts = Counter(tuple(str(r.get(k)) for k in (
        "capture_classification", "capture_metric_version", "capture_status",
        "capture_basis", "capture_coverage", "capture_reason",
    )) for r in rows)
    for contract, count in sorted(contracts.items()):
        print(f"    {count}건 · " + " | ".join(contract))
    if win_ratios:
        print(
            f"  승자 포획률: 중앙 {st.median(win_ratios)*100:.0f}% · "
            f"평균 {st.mean(win_ratios)*100:.0f}% · 유효 {len(win_ratios)}/{len(wins)}승"
        )
    if gave_back:
        print(
            f"  표본 MFE(+0.3 EntryR↑) 관측 후 순손실 마감: {len(gave_back)}건"
        )

    attributed = sum(1 for r in rows if r["strategy"] is not None)
    cell_recorded = sum(1 for r in rows if r["cell_recorded"])
    print(
        f"  귀속 가능 {attributed}/{len(rows)}건 "
        f"(봇 기록 {cell_recorded} · 진입 주문 사실로 재구성 {attributed - cell_recorded})"
    )

    _group(rows, "terminal_situation", "청산 사유별 (합계R 나쁜 순)", args.min_n)
    _group(rows, "strategy", "전략별 (합계R 나쁜 순)", args.min_n)
    _group(rows, "cell", "셀별 전략|국면|방향|스타일", args.min_n, name_width=46)
    _cross(rows, "terminal_situation", "strategy", "청산 사유 × 전략 (손실 큰 순)", args.min_n)
    _group(rows, "regret_kind", "사후 판정별", args.min_n)
    _group(rows, "symbol", "심볼별", args.min_n)
    _group(rows, "side", "방향별", args.min_n)
    _group(rows, "exit_channel", "청산 경로별", args.min_n)

    print("\n  ※ MFE는 관리 표본의 EntryR, 실현은 BlendedR이며 서로 나누거나 빼지 않습니다.")
    print("    legacy 비율은 포획률 집계에서 제외합니다. 낮은 포획률만으로 조기 청산을 단정하지 않습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
