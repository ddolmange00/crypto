#!/usr/bin/env python3
"""2차 보정 (2026-06-01): boot_audit_repair 로 재구성된 CLOSE 레코드의
파생 학습필드(pnl_pct / outcome / r_multiple) 충전.

배경
----
1차 복구(scripts/repair_trade_log_20260601.py)는 누락 체결을 order-log 기준으로
재삽입하고 pair_id 를 재연결했으나, REPAIR_RECONSTRUCTED CLOSE 레코드의
파생 학습필드(pnl_pct / r_multiple / outcome) 는 null 로 남았다 →
엔진 attribution(Donchian -28 손실, Breakdown 부분익절) 통계에 미반영 위험(S2).

본 스크립트는 **공식을 재유도하지 않고** trade_logger 의 실제 계산 함수
(`_compute_pnl_pct`, `_compute_r_multiple`)를 직접 호출해, 라이브 후크가
정상 동작했다면 기록했을 값과 동일하게 채운다(0-A: 추정 금지·재사용).

MFE/MAE 는 라이브 가격경로(스캔 주기 mark price excursion)에 의존하므로
order-log 만으로는 복원 불가 → **null 유지**(추정 금지). repair_derived 마커로
출처를 남긴다.

동시성
------
라이브 봇(trade_logger._save)이 같은 파일을 기록하므로, 읽기→쓰기 사이에
파일이 바뀌면(새 체결 append) 중단한다(sha256 가드). 멱등성: pnl_pct 가 이미
있는 레코드는 건드리지 않는다.

실행: python3 scripts/repair_trade_log_derived_fields_20260601.py [--apply]
(--apply 없으면 dry-run)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from engine.learn.review.trade_logger import _compute_pnl_pct, _compute_r_multiple  # noqa: E402

_LOG_PATH = _PROJECT_ROOT / "data" / "trade_log.json"

# 대상: 1차 복구로 재구성됐으나 파생필드가 null 인 CLOSE 레코드.
_TARGET_IDS = {"rep_bnb_close_1918", "rep_btc_close_1937", "rep_btc_close_1940"}
_DERIVED_NOTE = (
    "pnl_pct/outcome/r_multiple recomputed from orders.jsonl via "
    "trade_logger._compute_* (2026-06-01); mfe/mae unrecoverable "
    "(live price-path dependent) — left null"
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="실제 쓰기 (없으면 dry-run)")
    args = ap.parse_args()

    if not _LOG_PATH.exists():
        print(f"[ERROR] {_LOG_PATH} 없음")
        return 1

    sha_before = _sha(_LOG_PATH)
    trades = json.loads(_LOG_PATH.read_text(encoding="utf-8"))
    by_id = {t.get("id"): t for t in trades}

    changes = []
    for cid in _TARGET_IDS:
        c = by_id.get(cid)
        if c is None:
            print(f"[SKIP] {cid}: 레코드 없음")
            continue
        if c.get("pnl_pct") is not None:
            print(f"[SKIP] {cid}: pnl_pct 이미 존재 (멱등) → 건너뜀")
            continue
        op = by_id.get(c.get("pair_id"))
        if op is None:
            print(f"[SKIP] {cid}: opener(pair_id={c.get('pair_id')}) 없음")
            continue

        # trade_logger._attach_close_outcome_fields 와 동일 로직 (재사용).
        pnl = _compute_pnl_pct(op, c)
        outcome = "win" if pnl > 0 else ("loss" if pnl < 0 else "breakeven")
        r = _compute_r_multiple(op, c)
        new_vals = {
            "pnl_pct": round(pnl, 4),
            "outcome": outcome,
            "r_multiple": round(r, 4) if r is not None else None,
            "repair_derived": _DERIVED_NOTE,
        }
        changes.append((cid, c, new_vals))
        print(
            f"[{'APPLY' if args.apply else 'DRY'}] {cid}: "
            f"pnl_pct={new_vals['pnl_pct']} outcome={outcome} "
            f"r_multiple={new_vals['r_multiple']} (opener={op.get('id')} "
            f"{op.get('direction')} {op.get('signal')})"
        )

    if not changes:
        print("변경 대상 없음 (모두 이미 보정됐거나 누락).")
        return 0

    if not args.apply:
        print(f"\nDRY-RUN — {len(changes)}건. 실제 적용: --apply")
        return 0

    # 동시성 가드: 읽은 뒤 봇이 기록했으면 중단.
    if _sha(_LOG_PATH) != sha_before:
        print("[ABORT] 읽기 후 파일 변경 감지(봇 동시 기록). 재실행 필요.")
        return 2

    for _cid, rec, new_vals in changes:
        rec.update(new_vals)

    tmp = str(_LOG_PATH) + ".tmp_derivedfix"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(trades, f, ensure_ascii=False, indent=2)

    # 쓰기 직전 최종 재확인.
    if _sha(_LOG_PATH) != sha_before:
        os.remove(tmp)
        print("[ABORT] 쓰기 직전 파일 변경 감지(봇 동시 기록). 재실행 필요.")
        return 2

    os.replace(tmp, _LOG_PATH)
    print(f"\n✅ {len(changes)}건 보정 완료 → {_LOG_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
