#!/usr/bin/env python3
"""반복실수 cross-day ledger updater — observe/advisory·read-only 분석 CLI.

reports/daily_review/<date>/pack.json 의 closed trades 를 읽어 각 매매의 occurrence 를
data/mistake_ledger.jsonl 에 append 하고, 여러 날 반복된 mistake_id(recurring)를 stdout 출력.

거버넌스(불변):
- observe/advisory·read-only — 주문/리스크/파라미터/weapon_weights **무변경**.
  쓰는 것은 data/mistake_ledger.jsonl + data/mistake_ledger_state.json (로컬 관측 로그)뿐.
- rollback = 스크립트 미실행(+ 두 파일 삭제). 멱등(같은 date 재처리 skip).

Usage:
    python3 scripts/update_mistake_ledger.py [--date YYYY-MM-DD]
        --date 미지정 시 어제(KST).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any, Optional

# 프로젝트 루트를 import 경로에 추가(스크립트 직접 실행 대응).
_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from trade.learn import mistake_ledger as ml  # noqa: E402
from trade.infra.common.time_utils import KST, now_kst  # noqa: E402

logger = logging.getLogger("crypto.update_mistake_ledger")

_STATE_PATH = _ROOT / "data" / "mistake_ledger_state.json"
_REPORTS_DIR = _ROOT / "reports" / "daily_review"


def _load_state(path: Path = _STATE_PATH) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(state: dict[str, Any], path: Path = _STATE_PATH) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        logger.warning("[update_mistake_ledger] state write fail: %s", exc)


def _yesterday_kst() -> str:
    return (now_kst().astimezone(KST) - timedelta(days=1)).strftime("%Y-%m-%d")


def _load_pack_trades(date_kst: str) -> Optional[list[dict]]:
    """reports/daily_review/<date>/pack.json 의 closed trades 리스트(없으면 None)."""
    pack = _REPORTS_DIR / date_kst / "pack.json"
    if not pack.exists():
        logger.warning("[update_mistake_ledger] pack.json not found: %s", pack)
        return None
    try:
        data = json.loads(pack.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("[update_mistake_ledger] pack.json read fail %s: %s", pack, exc)
        return None
    trades = data.get("trades")
    if not isinstance(trades, list):
        return []
    return [t for t in trades if isinstance(t, dict)]


def _rebuild_ledger() -> int:
    """모든 pack date 를 위생 적용 재처리해 깨끗한 ledger 를 **atomic 재생성** (오염 청소).

    record_occurrence 가 학습 artifact(가짜 0분TP1) 를 skip / 추정청산 net_r 을 제외하므로,
    재빌드하면 기존 오염 행이 제거된 ledger 가 pack(SSOT)에서 재유도된다. observe/local-only.

    안전(Codex S2): 기존 ledger 를 먼저 지우지 않는다 — temp 파일에 빌드 후 atomic replace.
    중간 실패해도 기존 ledger 보존. ⚠️ M5 일일루틴과 동시 실행 금지(append/replace 레이스).
    """
    led_path = ml._PATH  # M5 런타임과 동일 canonical 경로
    tmp_path = led_path.with_suffix(led_path.suffix + ".rebuild.tmp")

    try:
        date_dirs = sorted(
            d.name for d in _REPORTS_DIR.iterdir()
            if d.is_dir() and (d / "pack.json").exists()
        )
    except OSError as exc:
        logger.warning("[update_mistake_ledger] rebuild: reports scan fail: %s", exc)
        return 1
    if not date_dirs:
        logger.warning("[update_mistake_ledger] rebuild: no pack dates found — abort (기존 ledger 보존)")
        return 1

    try:
        if tmp_path.exists():
            tmp_path.unlink()
    except OSError:
        pass

    total_recorded = 0
    total_trades = 0
    last_date: Optional[str] = None
    for date_kst in date_dirs:
        trades = _load_pack_trades(date_kst)
        if not trades:
            continue
        for rec in trades:
            total_trades += 1
            if ml.record_occurrence(rec, date_kst, path=tmp_path):
                total_recorded += 1
        last_date = date_kst

    # atomic replace — 빌드 성공분만 교체(중간 실패 시 기존 ledger 보존).
    try:
        led_path.parent.mkdir(parents=True, exist_ok=True)
        if tmp_path.exists():
            tmp_path.replace(led_path)
        elif led_path.exists():
            led_path.unlink()  # 0 occurrence(전부 artifact) → 빈 ledger
    except OSError as exc:
        logger.warning("[update_mistake_ledger] rebuild: atomic replace fail: %s", exc)
        return 1

    if last_date is not None:
        _save_state({"last_processed_date": last_date})
    logger.info(
        "[update_mistake_ledger] REBUILD: %d date(s), recorded %d/%d occurrence(s) "
        "(%d not recorded — fake-event skip / write-fail)",
        len(date_dirs), total_recorded, total_trades, total_trades - total_recorded,
    )
    _print_recurring()
    return 0


def _print_recurring() -> None:
    rows = ml.recurring(min_days=2)
    if not rows:
        print("recurring(min_days=2): none yet (need a mistake_id seen on >=2 distinct days)")
        return
    print(f"recurring(min_days=2): {len(rows)} pattern(s) repeated across multiple days")
    for r in rows:
        print(
            f"  count={r['count']:<3} n_days={r['n_days']} "
            f"recent_net_r={r['recent_net_r']} "
            f"[{r['first_seen']}..{r['last_seen']}]  {r['mistake_id']}"
        )


def main(argv: Optional[list[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="반복실수 cross-day ledger updater (observe/read-only)")
    parser.add_argument("--date", default=None, help="YYYY-MM-DD (미지정 시 어제 KST)")
    parser.add_argument(
        "--rebuild", action="store_true",
        help="기존 ledger 비우고 모든 pack 재처리 (학습 artifact 제외 청소)",
    )
    args = parser.parse_args(argv)

    if args.rebuild:
        return _rebuild_ledger()

    date_kst = args.date or _yesterday_kst()

    state = _load_state()
    if state.get("last_processed_date") == date_kst:
        logger.info("[update_mistake_ledger] date=%s already processed — skip (idempotent)", date_kst)
        _print_recurring()
        return 0

    trades = _load_pack_trades(date_kst)
    if trades is None:
        logger.info("[update_mistake_ledger] no pack for date=%s — nothing to do", date_kst)
        return 1

    recorded = 0
    for rec in trades:
        if ml.record_occurrence(rec, date_kst):
            recorded += 1

    state["last_processed_date"] = date_kst
    _save_state(state)
    logger.info(
        "[update_mistake_ledger] date=%s — recorded %d/%d trade occurrence(s)",
        date_kst, recorded, len(trades),
    )
    _print_recurring()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
