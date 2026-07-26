#!/usr/bin/env python3
"""포획률 분해 리포트 — "벌 수 있었던 것 중 얼마를 챙겼나"를 축별로 쪼갠다.

대표님 2026-07-26: "수익이라도 저 수수료 때문에 손실이면 너무 익절을 빨리한다는 뜻 아니야?"
그 질문의 답을 매번 손으로 SQL 짜지 않고 한 줄로 보기 위한 도구다.

포획률 = 실현 net-R ÷ 보유 중 도달했던 최대 유리 이동(MFE, EntryR).
  1.0 = 꼭지에서 청산 · 0.4 = 60% 반납 · 음수 = 수익권 갔다가 손실 마감.

두 소스를 쓴다:
  * ``exit_reviews.payload_json`` 의 ``peak_favorable_r`` / ``capture_ratio``
    (2026-07-26 이후 기록분 — 청산 시점에 봇이 스스로 남긴 값)
  * 그 이전 행은 두 필드가 없으므로 ``manage_decisions`` 의 ``max_favorable_r`` 최댓값으로
    **재구성**한다(같은 정의, 같은 단위). 재구성분은 리포트에 별도 표기한다 — 어디까지가 기록이고
    어디부터가 사후 계산인지 섞지 않기 위해서다.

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
import sqlite3
import statistics as st
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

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
    """position_id → in-trade MFE. 구 행(capture 필드 없음)을 메우는 사후 재구성."""
    rows = con.execute(
        "SELECT position_id, MAX(CAST(json_extract(record_json,'$.max_favorable_r') AS REAL)) AS peak "
        "FROM manage_decisions GROUP BY position_id"
    ).fetchall()
    return {r["position_id"]: r["peak"] for r in rows if r["peak"] is not None}


def _load(
    con: sqlite3.Connection,
    cells: Optional[Dict[str, Tuple[str, str, str, str]]] = None,
) -> List[dict]:
    peaks = _reconstructed_peaks(con)
    cells = cells or {}
    out: List[dict] = []
    for row in con.execute("SELECT position_id, payload_json FROM exit_reviews"):
        d = json.loads(row["payload_json"])
        realized = d.get("realized_net_r")
        if realized is None:
            continue
        peak = d.get("peak_favorable_r")
        recorded = peak is not None
        if peak is None:
            peak = peaks.get(row["position_id"])
        ratio = d.get("capture_ratio")
        if ratio is None and peak is not None and peak > 0:
            ratio = realized / peak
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
        buckets.setdefault(_bucket_name(r.get(key)), []).append(r)
    printable = [(k, v) for k, v in buckets.items() if len(v) >= min_n]
    if not printable:
        return
    print(f"\n── {label} ──")
    # 포획률은 **승자에서만** 의미가 있다: 손실 거래는 피크가 0 근처라 비율이 −300% 같은 잡음이 된다
    # (분모가 작을 때의 비율은 정보가 아니다). 그래서 승자 포획률과 승수를 따로 낸다.
    print(
        f"  {'구분':{name_width}} {'건수':>4} {'승':>3} {'승자포획':>8} "
        f"{'평균MFE':>8} {'평균실현':>8} {'합계R':>8}"
    )
    rank = sorted(printable, key=lambda kv: sum(x["realized"] for x in kv[1]))
    for name, items in rank:
        wins = [x for x in items if x["realized"] > 0]
        wr = [x["ratio"] for x in wins if x["ratio"] is not None]
        peaks = [x["peak"] for x in items if x["peak"] is not None]
        print(
            f"  {name[:name_width]:{name_width}} {len(items):>4} {len(wins):>3} "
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
    ap = argparse.ArgumentParser(description="포획률(MFE 대비 실현) 분해 리포트")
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
    rows = _load(con, cells)
    if not rows:
        print("청산 기록 없음")
        return 0

    recorded = sum(1 for r in rows if r["recorded"])
    wins = [r for r in rows if r["realized"] > 0]
    losses = [r for r in rows if r["realized"] <= 0]
    win_ratios = [r["ratio"] for r in wins if r["ratio"] is not None]
    gave_back = [r for r in losses if r["peak"] is not None and r["peak"] >= 0.3]

    print("=" * 78)
    print(f"포획률 리포트 — 청산 {len(rows)}건 (봇 기록 {recorded} · 사후 재구성 {len(rows)-recorded})")
    print("=" * 78)
    print(f"  총 net-R {sum(r['realized'] for r in rows):+.2f}R · 승 {len(wins)} / 패 {len(losses)}")
    if win_ratios:
        print(
            f"  승자 포획률: 중앙 {st.median(win_ratios)*100:.0f}% · "
            f"평균 {st.mean(win_ratios)*100:.0f}%  (100%=꼭지 청산)"
        )
        print(
            f"  승자 평균 MFE {st.mean([r['peak'] for r in wins if r['peak'] is not None]):.3f}R "
            f"→ 평균 실현 {st.mean([r['realized'] for r in wins]):.3f}R"
        )
        left = sum(r["peak"] - r["realized"] for r in wins if r["peak"] is not None)
        print(f"  ▶ 승자가 테이블에 두고 나온 총량: {left:+.1f}R")
    if gave_back:
        print(
            f"  수익권(+0.3R↑) 갔다가 손실 마감: {len(gave_back)}건 · "
            f"반납 {sum(r['peak']-r['realized'] for r in gave_back):+.1f}R"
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

    print("\n  ※ 포획률이 낮은 청산 사유 = 그 경로가 승자를 일찍 자른다는 뜻.")
    print("    MFE 는 높은데 실현이 낮은 그룹부터 손보면 된다.")
    print("    전략·셀 표는 수술 대상을 특정하기 위한 것이다 — 합계R 최하위 셀부터 본다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
