"""hypothesis_sets 저널 백로그를 한 번에 드레인하고 파일 공간을 회수한다.

배경(2026-09-20): ``_HYPOTHESIS_SET_RETENTION_SECONDS`` 가 30일이던 동안 이 저널은
한 행도 reap 되지 않았고, 행당 2.6~3.6MB 페이로드가 쌓여 ``runtime.sqlite3`` 가
42.5GB 로 불어났다. 같은 파일을 쓰는 모든 라이터가 ``database is locked`` 로 굶어
manage/exit 틱이 타임아웃하고 kill 이 ``worker_critical:manage`` 로 래치됐다.

상수를 2일로 내렸으므로 런타임의 calibration 틱(5분 주기)이 틱당 2,000행씩 알아서
드레인하지만, 백로그가 ~16,000행이면 40분이 걸린다. 이 스크립트는 **봇이 정지된
창에서** 같은 reaper 를 캡 없이 배치로 돌려 몇 분 안에 끝낸다.

사용:
    .venv-win\\Scripts\\python.exe scripts\\ops\\drain_hypothesis_journal.py
    .venv-win\\Scripts\\python.exe scripts\\ops\\drain_hypothesis_journal.py --no-vacuum

삭제 규칙은 스토어 자신의 ``reap_hypothesis_sets`` 그대로다 — 심볼당 최신 행,
보존창 직전 행, 최신 sealed 행은 어떤 경우에도 남는다(CAS 베이스라인 보존).
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone

# scripts/ops/<this file> -> scripts/ops -> scripts -> repo root (dirname 세 번).
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, "00_auto_trade", "src"))

from auto_trade.storage.scenario_store import (  # noqa: E402
    _HYPOTHESIS_SET_RETENTION_SECONDS,
    SqliteScenarioStore,
)

DB_PATH = os.path.join(REPO_ROOT, "data", "auto_trade_runtime", "runtime.sqlite3")
BATCH = 2000


def _stamp() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _size_gb(path: str) -> float:
    total = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            total += os.path.getsize(path + suffix)
        except OSError:
            pass
    return total / 1e9


def _row_count(path: str) -> int:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=20)
    try:
        return connection.execute("SELECT COUNT(*) FROM hypothesis_sets").fetchone()[0]
    finally:
        connection.close()


def _assert_bot_stopped(path: str) -> None:
    """봇이 돌고 있으면 락 경합으로 드레인이 기어간다 — 먼저 멈추게 한다.

    ``sqlite3.connect`` 는 파일이 없어도 OperationalError 를 던지므로(경로 오타 =
    "unable to open database file"), 락 경합과 경로 오류를 **먼저 분리**한다. 둘을
    뭉뚱그리면 경로가 틀렸을 때 "봇이 돌고 있다"는 엉뚱한 진단을 낸다.
    """
    if not os.path.isfile(path):
        raise SystemExit(f"[중단] DB 파일이 없습니다: {path}\n"
                         f"        경로를 확인하십시오 (repo root 기준 data/auto_trade_runtime/).")
    # 락 시도 1회는 봇 가동 여부를 판정하지 못한다 — 2026-09-20 실사고: 봇이 쓰기를
    # 쉬던 순간에 통과해 드레인이 돌았고, 봇의 exit/manage/entry 틱이 5회 연속
    # 타임아웃해 worker death -> supervisor 재시작까지 갔다. manage 틱이 5초 주기이므로
    # 1초 간격 6회 중 한 번이라도 막히면 봇이 살아 있다고 판정한다.
    for attempt in range(6):
        connection = sqlite3.connect(path, timeout=1)
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("ROLLBACK")
        except sqlite3.OperationalError as exc:
            raise SystemExit(
                f"[중단] runtime.sqlite3 쓰기 락을 잡지 못했습니다 ({exc}).\n"
                f"        봇이 아직 돌고 있습니다. 먼저 './ctl bot stop' 후 다시 실행하십시오."
            ) from exc
        finally:
            connection.close()
        if attempt < 5:
            time.sleep(1.0)


def _checkpoint(path: str):
    """배치마다 WAL 을 잘라낸다 — 디스크 여유가 40GB 뿐이라 WAL 폭주를 못 견딘다."""
    connection = sqlite3.connect(path, timeout=120)
    try:
        return connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    finally:
        connection.close()


def _vacuum(path: str) -> None:
    """드레인 뒤에만 부른다 — 임시 공간은 삭제 후 크기만큼만 필요하다."""
    connection = sqlite3.connect(path, timeout=7200)
    try:
        connection.execute("VACUUM")
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-vacuum", action="store_true",
                        help="행만 지우고 파일 공간 회수(VACUUM)는 건너뛴다")
    args = parser.parse_args()

    retention_days = _HYPOTHESIS_SET_RETENTION_SECONDS / 86400.0
    print(f"[{_stamp()}] DB={DB_PATH}")
    print(f"[{_stamp()}] retention={retention_days:.2f}일  batch={BATCH}")
    _assert_bot_stopped(DB_PATH)

    before_rows = _row_count(DB_PATH)
    before_size = _size_gb(DB_PATH)
    print(f"[{_stamp()}] 시작: rows={before_rows:,}  size={before_size:.2f}GB", flush=True)

    store = SqliteScenarioStore(DB_PATH)
    now = datetime.now(timezone.utc)
    total = 0
    batch_no = 0
    try:
        while True:
            batch_no += 1
            started = time.time()
            reaped = store.reap_hypothesis_sets(
                now, retention_seconds=_HYPOTHESIS_SET_RETENTION_SECONDS, max_delete=BATCH
            )
            total += reaped
            _checkpoint(DB_PATH)
            print(f"[{_stamp()}] 배치 {batch_no}: 삭제={reaped:,} 누적={total:,} "
                  f"({time.time() - started:.1f}s, size={_size_gb(DB_PATH):.2f}GB)", flush=True)
            if reaped == 0:
                break
    finally:
        store.close()

    after_rows = _row_count(DB_PATH)
    print(f"[{_stamp()}] 드레인 완료: rows {before_rows:,} -> {after_rows:,} "
          f"(삭제 {total:,})", flush=True)

    if args.no_vacuum:
        print(f"[{_stamp()}] VACUUM 건너뜀 — 파일은 {_size_gb(DB_PATH):.2f}GB 그대로입니다 "
              f"(freelist 재사용이라 더 커지지는 않습니다).")
        return 0

    print(f"[{_stamp()}] VACUUM 시작 — 몇 분 걸립니다. 중간에 끊지 마십시오.", flush=True)
    started = time.time()
    _vacuum(DB_PATH)
    print(f"[{_stamp()}] VACUUM 완료 ({time.time() - started:.0f}s): "
          f"{before_size:.2f}GB -> {_size_gb(DB_PATH):.2f}GB", flush=True)
    print(f"[{_stamp()}] 이제 './ctl bot start' 로 봇을 올리십시오.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
