"""KST 일 단위 전략별 사전집계(롤업) — 원장 재스캔 제거 (DESIGN_FLESH_AND_SKIN §2-D L3).

문제(실측 근거): "최근 N일 전략별 성적"이 요청마다 ``exit_reviews`` 전량 파싱 + 체결 원장 조인이라
LLM 컨텍스트·데스크 카드가 같은 계산을 매번 반복한다. 이 모듈은 그 집계를 **하루 한 셀**로 굳혀
읽기를 O(일수)로 만든다.

계약:

* 소스는 봇 원장 **read-only**(``learning.sqlite3`` exit_reviews + ``runtime.sqlite3``
  shadow_account_fills·execution_order_facts). 롤업 DB 는 데스크 소유의 **별도 파일**이라
  봇 스토어에 어떤 쓰기도 하지 않는다.
* 재판정 0 — 봇이 남긴 ``realized_net_r``·``fee_quote`` 의 인용 + 합산뿐이다.
* **증분 갱신**: 하루 셀은 (a) 오늘(KST)이거나 (b) 그 날의 소스 워터마크가 바뀐 경우에만
  재계산한다. 워터마크 = (청산 행 수, 청산 MAX(rowid), 그 포지션들의 체결 행 수, 체결 MAX(rowid),
  체결 수수료 합). 수수료 합까지 넣는 이유: 체결 행은 펀딩 정산으로 **제자리 갱신**될 수 있어
  행 수·rowid 만으로는 과거 날짜의 비용 변화를 못 잡는다. 워터마크는 두 DB 를
  ``ATTACH ... mode=ro`` 로 붙여 SQL 집계 한 번으로 뽑으므로, 바뀌지 않은 날은 파이썬 파싱이
  일어나지 않는다(청산 원장은 포지션당 1행 append-only — 재복기 충돌은 봇이 거부한다).
* 실패는 실패로 보이게(``available=False`` + ``reason``) — 빈 롤업을 "성적 없음"으로 위장하지 않는다.

집계 정의(모호하지 않게 못 박는다):

* ``kst_day``   = ``exit_reviews.closed_at`` 의 KST 달력일(청산 시각 = 그날의 매매).
* ``strategy_id`` = position_id 의 scenario 세그먼트로 ``execution_order_facts`` 조회.
  기록이 없으면 ``unattributed``(지어내지 않는다).
* ``closes``   = 그 날 종결된 포지션(=exit_reviews 행) 수.
* ``wins``     = ``realized_net_r > 0`` 인 행 수. ``net_r_sum``/``net_r_n`` 은 값이 있는 행만.
* ``fees_quote`` = 그 포지션들의 **전 체결**(진입·추가·청산) ``fee_quote`` 합 — 포지션 총비용이며
  '그날 발생한 수수료'가 아니다(진입일이 다르면 그 비용도 청산일 셀에 실린다).
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LEARNING_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "learning.sqlite3"
DEFAULT_RUNTIME_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "runtime.sqlite3"
DEFAULT_ROLLUP_DB = PROJECT_ROOT / "data" / "auto_trade_runtime" / "desk_rollups.sqlite3"

ROLLUP_SCHEMA_VERSION = 1
UNATTRIBUTED = "unattributed"
_KST = timezone(timedelta(hours=9))
#: KST 달력일 표현식 — 봇 원장의 시각은 tz-aware ISO 이므로 sqlite datetime() 이 UTC 로 정규화한 뒤
#: +9h 를 적용한다(대시보드 liveness 집계와 같은 식 — 이원화 금지).
_KST_DAY_SQL = "substr(datetime({column},'+9 hours'),1,10)"
_IN_CHUNK = 400


def _kst_day_expr(column: str) -> str:
    return _KST_DAY_SQL.format(column=column)


def _now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return now


def _ensure_rollup_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS daily_strategy_rollup (
            kst_day TEXT NOT NULL,
            strategy_id TEXT NOT NULL,
            closes INTEGER NOT NULL,
            wins INTEGER NOT NULL,
            net_r_sum REAL,
            net_r_n INTEGER NOT NULL,
            fees_quote REAL NOT NULL,
            refreshed_at TEXT NOT NULL,
            PRIMARY KEY (kst_day, strategy_id)
        );
        CREATE TABLE IF NOT EXISTS rollup_watermarks (
            kst_day TEXT PRIMARY KEY,
            exit_rows INTEGER NOT NULL,
            exit_max_rowid INTEGER NOT NULL,
            fill_rows INTEGER NOT NULL,
            fill_max_rowid INTEGER NOT NULL,
            fill_fee_sum REAL NOT NULL,
            refreshed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS rollup_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    connection.execute(
        "INSERT OR REPLACE INTO rollup_meta VALUES ('schema_version', ?)",
        (str(ROLLUP_SCHEMA_VERSION),),
    )
    connection.commit()
    return connection


def _open_sources(learning_db: Path, runtime_db: Path) -> tuple[sqlite3.Connection, bool]:
    """learning(ro) 연결 + runtime(ro) ATTACH. 두 번째 반환값 = runtime 부착 여부."""
    connection = sqlite3.connect(
        f"{Path(learning_db).resolve().as_uri()}?mode=ro", uri=True, timeout=5.0
    )
    connection.row_factory = sqlite3.Row
    attached = False
    if Path(runtime_db).exists():
        connection.execute(
            "ATTACH DATABASE ? AS rt",
            (f"{Path(runtime_db).resolve().as_uri()}?mode=ro",),
        )
        attached = True
    return connection, attached


def _source_watermarks(
    connection: sqlite3.Connection, *, attached: bool
) -> tuple[dict[str, tuple[int, int, int, int, float]], int]:
    """일별 (청산행수, 청산 MAX rowid, 체결행수, 체결 MAX rowid, 체결 수수료합) + 파싱불가 행 수."""
    day = _kst_day_expr("e.closed_at")
    if attached:
        sql = (
            f"SELECT {day} AS kst_day, COUNT(DISTINCT e.rowid) AS exit_rows, "
            "MAX(e.rowid) AS exit_max_rowid, COUNT(f.rowid) AS fill_rows, "
            "COALESCE(MAX(f.rowid), 0) AS fill_max_rowid, "
            "COALESCE(SUM(f.fee_quote), 0.0) AS fill_fee_sum "
            "FROM exit_reviews e "
            "LEFT JOIN rt.shadow_account_fills f ON f.position_id = e.position_id "
            "GROUP BY kst_day"
        )
    else:
        sql = (
            f"SELECT {day} AS kst_day, COUNT(*) AS exit_rows, MAX(rowid) AS exit_max_rowid, "
            "0 AS fill_rows, 0 AS fill_max_rowid, 0.0 AS fill_fee_sum "
            "FROM exit_reviews e GROUP BY kst_day"
        )
    marks: dict[str, tuple[int, int, int, int, float]] = {}
    unparseable = 0
    for row in connection.execute(sql):
        if row["kst_day"] is None:
            unparseable += int(row["exit_rows"] or 0)
            continue
        marks[str(row["kst_day"])] = (
            int(row["exit_rows"] or 0),
            int(row["exit_max_rowid"] or 0),
            int(row["fill_rows"] or 0),
            int(row["fill_max_rowid"] or 0),
            round(float(row["fill_fee_sum"] or 0.0), 8),
        )
    return marks, unparseable


def _chunks(values: list[str]) -> list[list[str]]:
    return [values[i : i + _IN_CHUNK] for i in range(0, len(values), _IN_CHUNK)]


def _strategy_by_position(
    connection: sqlite3.Connection, position_ids: list[str], *, attached: bool
) -> dict[str, str]:
    """position_id → strategy_id (scenario 세그먼트로 execution_order_facts 조회)."""
    if not attached or not position_ids:
        return {}
    scenario_of = {pid: str(pid).split(":")[0] for pid in position_ids}
    scenarios = sorted({sid for sid in scenario_of.values() if sid})
    by_scenario: dict[str, str] = {}
    for chunk in _chunks(scenarios):
        marks = ",".join("?" for _ in chunk)
        rows = connection.execute(
            "SELECT scenario_id, strategy_id FROM rt.execution_order_facts "  # noqa: S608 — 자리표시자만 보간
            f"WHERE scenario_id IN ({marks}) AND strategy_id IS NOT NULL",
            chunk,
        ).fetchall()
        for row in rows:
            by_scenario.setdefault(str(row["scenario_id"]), str(row["strategy_id"]))
    return {
        pid: by_scenario.get(scenario, UNATTRIBUTED)
        for pid, scenario in scenario_of.items()
    }


def _fees_by_position(
    connection: sqlite3.Connection, position_ids: list[str], *, attached: bool
) -> dict[str, float]:
    if not attached or not position_ids:
        return {}
    fees: dict[str, float] = {}
    for chunk in _chunks(sorted(set(position_ids))):
        marks = ",".join("?" for _ in chunk)
        rows = connection.execute(
            "SELECT position_id, SUM(fee_quote) AS fees FROM rt.shadow_account_fills "  # noqa: S608
            f"WHERE position_id IN ({marks}) GROUP BY position_id",
            chunk,
        ).fetchall()
        for row in rows:
            try:
                fees[str(row["position_id"])] = float(row["fees"] or 0.0)
            except (TypeError, ValueError):
                continue
    return fees


def _recompute_day(
    connection: sqlite3.Connection, kst_day: str, *, attached: bool
) -> list[tuple[str, int, int, float | None, int, float]]:
    """그 날의 (strategy_id, closes, wins, net_r_sum, net_r_n, fees) 셀들."""
    day = _kst_day_expr("closed_at")
    rows = connection.execute(
        f"SELECT position_id, realized_net_r FROM exit_reviews WHERE {day} = ?",  # noqa: S608
        (kst_day,),
    ).fetchall()
    position_ids = [str(row["position_id"]) for row in rows]
    strategies = _strategy_by_position(connection, position_ids, attached=attached)
    fees = _fees_by_position(connection, position_ids, attached=attached)

    cells: dict[str, dict[str, float]] = {}
    seen_positions: set[str] = set()
    for row in rows:
        pid = str(row["position_id"])
        strategy = strategies.get(pid, UNATTRIBUTED)
        cell = cells.setdefault(
            strategy,
            {"closes": 0, "wins": 0, "net_r_sum": 0.0, "net_r_n": 0, "fees": 0.0},
        )
        cell["closes"] += 1
        value = row["realized_net_r"]
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            cell["net_r_sum"] += float(value)
            cell["net_r_n"] += 1
            if float(value) > 0.0:
                cell["wins"] += 1
        # 수수료는 포지션 단위 합이라 같은 포지션이 두 번 세어지지 않게 한다.
        if pid not in seen_positions:
            seen_positions.add(pid)
            cell["fees"] += fees.get(pid, 0.0)
    return [
        (
            strategy,
            int(cell["closes"]),
            int(cell["wins"]),
            round(cell["net_r_sum"], 6) if cell["net_r_n"] else None,
            int(cell["net_r_n"]),
            round(cell["fees"], 8),
        )
        for strategy, cell in sorted(cells.items())
    ]


def refresh_rollups(
    *,
    learning_db: Path | str = DEFAULT_LEARNING_DB,
    runtime_db: Path | str = DEFAULT_RUNTIME_DB,
    rollup_db: Path | str = DEFAULT_ROLLUP_DB,
    now: datetime | None = None,
) -> dict:
    """증분 갱신 — 오늘 + 소스가 바뀐 날만 재계산한다."""
    learning_path, runtime_path = Path(learning_db), Path(runtime_db)
    rollup_path = Path(rollup_db)
    moment = _now(now)
    today = moment.astimezone(_KST).date().isoformat()
    out: dict = {
        "available": False,
        "reason": None,
        "kst_today": today,
        "recomputed_days": [],
        "unchanged_days": [],
        "rows": 0,
        "unparseable_closed_at": 0,
        "fees_available": runtime_path.exists(),
        "rollup_db": str(rollup_path),
        "refreshed_at": moment.isoformat(),
    }
    if not learning_path.exists():
        out["reason"] = f"청산 원장 없음: {learning_path.name}"
        return out

    try:
        source, attached = _open_sources(learning_path, runtime_path)
    except sqlite3.Error as exc:
        out["reason"] = f"원장 열기 실패: {exc}"
        return out
    try:
        try:
            marks, unparseable = _source_watermarks(source, attached=attached)
        except sqlite3.Error as exc:
            out["reason"] = f"워터마크 집계 실패: {exc}"
            return out
        out["unparseable_closed_at"] = unparseable

        rollup = _ensure_rollup_db(rollup_path)
        try:
            stored = {
                str(row["kst_day"]): (
                    int(row["exit_rows"]),
                    int(row["exit_max_rowid"]),
                    int(row["fill_rows"]),
                    int(row["fill_max_rowid"]),
                    round(float(row["fill_fee_sum"]), 8),
                )
                for row in rollup.execute("SELECT * FROM rollup_watermarks")
            }
            stale = [day for day in stored if day not in marks]
            targets = sorted(
                day
                for day, mark in marks.items()
                if day == today or stored.get(day) != mark
            )
            for day in stale:
                rollup.execute("DELETE FROM daily_strategy_rollup WHERE kst_day = ?", (day,))
                rollup.execute("DELETE FROM rollup_watermarks WHERE kst_day = ?", (day,))
            for day in targets:
                try:
                    cells = _recompute_day(source, day, attached=attached)
                except sqlite3.Error as exc:
                    out["reason"] = f"{day} 재계산 실패: {exc}"
                    rollup.commit()
                    return out
                rollup.execute("DELETE FROM daily_strategy_rollup WHERE kst_day = ?", (day,))
                rollup.executemany(
                    "INSERT INTO daily_strategy_rollup VALUES (?,?,?,?,?,?,?,?)",
                    [
                        (day, strategy, closes, wins, net_r_sum, net_r_n, fees,
                         moment.isoformat())
                        for strategy, closes, wins, net_r_sum, net_r_n, fees in cells
                    ],
                )
                rollup.execute(
                    "INSERT OR REPLACE INTO rollup_watermarks VALUES (?,?,?,?,?,?,?)",
                    (day, *marks[day], moment.isoformat()),
                )
                out["rows"] += len(cells)
            rollup.commit()
            out.update({
                "available": True,
                "recomputed_days": targets,
                "unchanged_days": sorted(set(marks) - set(targets)),
                "stale_days_removed": sorted(stale),
            })
            return out
        finally:
            rollup.close()
    finally:
        source.close()


def daily_strategy_rows(
    *,
    rollup_db: Path | str = DEFAULT_ROLLUP_DB,
    kst_day: str | None = None,
    days: int | None = None,
    now: datetime | None = None,
) -> list[dict]:
    """롤업 조회 — 특정 KST 일 또는 최근 ``days`` 일(없으면 전체). 파일 부재 = 빈 리스트."""
    path = Path(rollup_db)
    if not path.exists():
        return []
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
    except sqlite3.Error:
        return []
    connection.row_factory = sqlite3.Row
    try:
        if kst_day is not None:
            rows = connection.execute(
                "SELECT * FROM daily_strategy_rollup WHERE kst_day = ? "
                "ORDER BY net_r_sum IS NULL, net_r_sum DESC, strategy_id",
                (kst_day,),
            ).fetchall()
        elif days is not None:
            floor = (
                _now(now).astimezone(_KST).date() - timedelta(days=max(0, int(days) - 1))
            ).isoformat()
            rows = connection.execute(
                "SELECT * FROM daily_strategy_rollup WHERE kst_day >= ? "
                "ORDER BY kst_day DESC, strategy_id",
                (floor,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM daily_strategy_rollup ORDER BY kst_day DESC, strategy_id"
            ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        connection.close()
    return [dict(row) for row in rows]


def main() -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="KST 일·전략 롤업 증분 갱신")
    parser.add_argument("--data-dir", default=str(DEFAULT_ROLLUP_DB.parent))
    args = parser.parse_args()
    data_dir = Path(args.data_dir)
    result = refresh_rollups(
        learning_db=data_dir / "learning.sqlite3",
        runtime_db=data_dir / "runtime.sqlite3",
        rollup_db=data_dir / DEFAULT_ROLLUP_DB.name,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("available") else 1


if __name__ == "__main__":
    raise SystemExit(main())
