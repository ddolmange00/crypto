#!/usr/bin/env python3
"""오판된 exit-regret verdict 를 지워 교정된 분류기로 재판정시킨다 (2026-07-22 일회성 교정).

배경 — 대표님 지적: "손절후 0.03R 이동했다고 잘한매매? 뭔 개병신같은 매매복기냐."

``classify_exit_regret`` 의 손실-청산 분기가 **else 분기**였다: 청산 후 반등이 tau(0.25R)를
넘지만 않으면 무엇이든 ``CORRECT_INVALIDATION`` = "옳은 손절" = verdict ``good`` 이 됐다.
그래서 청산 후 −0.03R(노이즈) 움직인 매매가 "잘한 매매"로 칭찬받았고, 더 나쁘게는 markout 이
**양수**(청산 후 오히려 유리하게 감)인 매매까지 "청산 후 계속 불리"라는 문구로 표시됐다.

분류기는 고쳤다(밴드 |m| <= tau 는 ``INDECISIVE`` = 판정 보류). 그러나 verdict 는 설계상
**불변**(``_reviewed_ids`` 게이트 + 충돌 가드)이라, 이미 영속된 오판은 코드 수정만으로는
갱신되지 않는다. 이 스크립트는 그 오판 행만 삭제해 다음 review 배치가 교정된 분류기로
다시 판정하게 한다.

삭제 대상 = 손실/스크래치 청산(``realized_net_r <= 0``)이면서 markout 이 밴드 안(|m| <= tau)인 행.
= 새 분류기가 ``INDECISIVE`` 로 판정할, 즉 현재 값이 확실히 틀린 행만. 그 외는 건드리지 않는다.

실행 전 반드시 백업할 것:
    cp data/auto_trade_runtime/learning.sqlite3 data/auto_trade_runtime/learning.sqlite3.bak

사용:
    python3 scripts/ops/repurge_false_exit_verdicts.py            # 미리보기(dry-run)
    python3 scripts/ops/repurge_false_exit_verdicts.py --apply    # 실제 삭제
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = Path("data/auto_trade_runtime/learning.sqlite3")
# attribution.DEFAULT_REGRET_THRESHOLD_R 와 같은 값. 여기 하드코딩하는 이유 = 이 스크립트는
# auto_trade 패키지 import 없이 어떤 셸에서도 돌아야 하는 일회성 운영 도구이기 때문.
TAU = 0.25


def affected(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    connection.row_factory = sqlite3.Row
    rows = connection.execute(
        "SELECT position_id, verdict, regret_kind, realized_net_r, markout_final_r"
        " FROM exit_reviews"
    ).fetchall()
    return [
        row
        for row in rows
        if row["realized_net_r"] is not None
        and row["realized_net_r"] <= 0
        and row["markout_final_r"] is not None
        and abs(row["markout_final_r"]) <= TAU
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--apply", action="store_true", help="실제로 삭제(기본은 미리보기)")
    args = parser.parse_args()

    if not args.db.exists():
        print(f"DB 없음: {args.db}", file=sys.stderr)
        return 1

    connection = sqlite3.connect(str(args.db), timeout=5.0, isolation_level=None)
    try:
        rows = affected(connection)
        total = connection.execute("SELECT COUNT(*) FROM exit_reviews").fetchone()[0]
        print(f"전체 {total}건 · 오판(재판정 대상) {len(rows)}건 (|markout| <= {TAU}, netR <= 0)")
        for row in rows:
            drift = row["markout_final_r"]
            note = "청산 후 오히려 유리" if drift > 0 else "노이즈 수준"
            print(
                f"  {row['position_id'][-38:]}  verdict={row['verdict']}"
                f" kind={row['regret_kind']} netR={row['realized_net_r']:+.3f}"
                f" markout={drift:+.3f} ({note})"
            )
        if not rows:
            print("교정할 행이 없습니다.")
            return 0
        if not args.apply:
            print("\n미리보기입니다. 실제로 지우려면 --apply 를 붙이세요(백업 먼저).")
            return 0
        for row in rows:
            connection.execute(
                "DELETE FROM exit_reviews WHERE position_id=?", (row["position_id"],)
            )
        print(f"\n삭제 {len(rows)}건 완료 — 다음 review 배치가 교정된 분류기로 재판정합니다.")
        print(f"잔존 {connection.execute('SELECT COUNT(*) FROM exit_reviews').fetchone()[0]}건")
        return 0
    finally:
        connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
