#!/usr/bin/env python3
"""일회성 소급 복원 — 구 ``exit_reviews`` 행에 귀속 축(cell_key 4축)을 채운다 (P2-D0-c).

왜: 2026-07-26 이전 청산 리뷰 108건은 ``strategy_id``/셀 축이 없이 기록됐고, 사후 조인 대상인
``scenarios`` 는 Layer-0 reaper 가 지운다(실측 0/108 생존). 그래서 "이 손실이 어느 무기에서 나왔나"를
답할 수 없었다. 다만 **불변 진입 주문 사실**(``execution_order_facts`` × ``effect_outbox.action='entry'``)
은 108/108 살아 있어서 **추정 없이** 복원이 가능하다.

무엇을 하나 (엄격히 additive):
  * 귀속 축이 없는 행만 대상. 이미 있는 행은 건드리지 않는다.
  * 봇과 **같은 귀속 규칙**을 쓴다(``scripts.analysis.capture_audit.entry_cells`` = ENTRY 주문 사실만,
    조각 전원이 하나의 완전한 셀에 합의할 때만). 불완전·불일치는 복원 포기 — 빈칸이 정답이다.
  * ``payload_json`` 에 4개 키만 추가하고 **다른 키는 한 글자도 바꾸지 않는다**(쓰기 전 대조 검증).
    직렬화는 저장소(``learn/exit_review._payload_json``)와 동일한 정규형(sort_keys·구분자·ASCII)이라
    복원된 행은 향후 재계산 payload 와 byte-identical 이다.
  * 판정 내용(verdict/regret/R)은 절대 재계산하지 않는다 — 이 스크립트는 라벨만 붙인다.
  * **복원 한계(legacy action-migration, HF-2 5c)**: 귀속은 ``execution_order_facts`` 의 ENTRY 주문
    사실에 의존한다. ``effect_outbox.action`` 컬럼이 생기기 전의 행은 부팅 시 보수적으로 ``ENTRY`` 로
    backfill 되었고(``infra/effect_store._initialize``: 예약을 가진 legacy effect = 위험 증가 = ENTRY),
    ADD 였는지 ENTRY 였는지는 그 시점에 복원 불가였다. 따라서 그 코호트에서는 (a) ADD 조각이 ENTRY 로
    보여 셀 합의가 어긋나거나 (b) ``strategy_id``/``style`` 자체가 NULL 이다. 두 경우 모두 이 스크립트는
    **빈칸을 남긴다**(추정 라벨 금지) — 즉 legacy 구간의 미복원은 결함이 아니라 이 한계의 정직한 표현이다.

기본은 ``--dry-run``(읽기만). 실제 쓰기는 ``--apply``. 쓰기는 ``BEGIN IMMEDIATE`` 단일 트랜잭션이며,
실패하면 전량 롤백한다. 봇을 세우지 않아도 안전하지만(WAL·리뷰어는 기존 행을 재작성하지 않는다),
되돌리기 여유를 두려면 ``--apply`` 전에 learning.sqlite3 를 복사해 두면 된다.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.analysis.capture_audit import (  # noqa: E402  (path shim must precede)
    _CELL_KEYS,
    _DEFAULT_DB,
    _DEFAULT_RUNTIME_DB,
    _connect,
    entry_cells,
)


def _canonical(payload: dict) -> str:
    """저장소와 동일한 정규 직렬화 (learn/exit_review._payload_json 과 같은 인자)."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def plan_backfill(
    reviews: Sequence[Tuple[str, str]],
    cells: Dict[str, Tuple[str, str, str, str]],
) -> Tuple[List[Tuple[str, str]], Dict[str, int]]:
    """(position_id, payload_json) 목록 → 쓸 UPDATE 목록 + 집계.

    반환된 UPDATE 는 원본 payload 에 4개 축만 더한 것이며, 그 외 키가 하나라도 달라지면
    ``ValueError`` 로 실패한다(조용한 손상 금지).
    """
    updates: List[Tuple[str, str]] = []
    stats = {"total": 0, "already": 0, "resolved": 0, "unresolvable": 0}
    for position_id, payload_json in reviews:
        stats["total"] += 1
        payload = json.loads(payload_json)
        if any(key in payload for key in _CELL_KEYS):
            stats["already"] += 1
            continue
        axes = cells.get(position_id)
        if axes is None:
            stats["unresolvable"] += 1
            continue
        enriched = dict(payload)
        enriched.update(dict(zip(_CELL_KEYS, axes)))
        untouched = {k: v for k, v in enriched.items() if k not in _CELL_KEYS}
        if untouched != payload:
            raise ValueError(f"payload would change beyond the cell axes: {position_id}")
        stats["resolved"] += 1
        updates.append((position_id, _canonical(enriched)))
    return updates, stats


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="구 청산 리뷰에 귀속 축 소급 복원 (additive)")
    ap.add_argument("--db", type=Path, default=_DEFAULT_DB)
    ap.add_argument("--runtime-db", type=Path, default=_DEFAULT_RUNTIME_DB)
    ap.add_argument(
        "--apply", action="store_true", help="실제로 쓴다(기본은 dry-run 읽기 전용)"
    )
    args = ap.parse_args(argv)

    for path in (args.db, args.runtime_db):
        if not path.exists():
            print(f"DB 없음: {path}")
            return 1

    cells = entry_cells(_connect(args.runtime_db))
    with _connect(args.db) as read_con:
        reviews = [
            (row["position_id"], row["payload_json"])
            for row in read_con.execute(
                "SELECT position_id, payload_json FROM exit_reviews"
            )
        ]
    updates, stats = plan_backfill(reviews, cells)

    print(
        f"청산 리뷰 {stats['total']}건 · 이미 귀속 {stats['already']} · "
        f"복원 가능 {stats['resolved']} · 복원 불가 {stats['unresolvable']}"
    )
    if not updates:
        print("쓸 것이 없습니다.")
        return 0
    if not args.apply:
        for position_id, _ in updates[:5]:
            print(f"  (dry-run) {position_id} → {dict(zip(_CELL_KEYS, cells[position_id]))}")
        print(f"  ... 총 {len(updates)}건. 실제 반영은 --apply")
        return 0

    con = sqlite3.connect(str(args.db), timeout=30.0, isolation_level=None)
    try:
        con.execute("BEGIN IMMEDIATE")
        for position_id, payload_json in updates:
            con.execute(
                "UPDATE exit_reviews SET payload_json = ? WHERE position_id = ?",
                (payload_json, position_id),
            )
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()
    print(f"복원 완료 {len(updates)}건 (판정 내용은 변경되지 않았습니다)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
