"""Truthful pending-entry projection for the operator desk."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import scripts.ops.desk_data as desk_data


NOW = datetime(2026, 8, 5, 14, 30, tzinfo=timezone.utc)


def _runtime(state: str, *, occurred_at: datetime = NOW) -> str:
    return json.dumps(
        {
            "scenario_id": "ignored-by-projection",
            "leg_id": "leg1",
            "state": state,
            "revision": 1,
            "last_occurred_at": occurred_at.isoformat(),
            "seen_event_ids": [],
        },
        separators=(",", ":"),
        sort_keys=True,
    )


def _candidate(
    scenario_id: str,
    *,
    symbol: str = "BTCUSDT",
    side: str = "short",
    created_at: datetime = NOW,
    role: str = "leg1",
    max_wait_seconds: float = 2700.0,
) -> dict:
    return {
        "scenario_id": scenario_id,
        "symbol": symbol,
        "strategy_id": "test_strategy",
        "side": side,
        "created_at": created_at.isoformat(),
        "expires_at": None,
        "legs": [
            {
                "leg_id": "leg1",
                "role": role,
                "band": {"low": 100.0, "high": 101.0, "reference": 100.5},
                "trigger": {
                    "not_before": created_at.isoformat(),
                    "max_wait_seconds": max_wait_seconds,
                },
            }
        ],
        "invalidation": {"boundary": 102.0},
        "payoff": {
            "targets": [
                {"band": {"low": 97.0, "high": 98.0, "reference": 97.5}}
            ]
        },
    }


def _db(tmp_path):
    path = tmp_path / "runtime.sqlite3"
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE scenarios (
            scenario_id TEXT PRIMARY KEY,
            candidate_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            status TEXT NOT NULL
        );
        CREATE TABLE scenario_legs (
            scenario_id TEXT NOT NULL,
            leg_id TEXT NOT NULL,
            runtime_json TEXT NOT NULL,
            revision INTEGER NOT NULL,
            PRIMARY KEY (scenario_id, leg_id)
        );
        """
    )
    con.close()
    return path


def _insert(path, candidate: dict, state: str) -> None:
    con = sqlite3.connect(path)
    con.execute(
        "INSERT INTO scenarios VALUES (?, ?, ?, ?, 'active')",
        (
            candidate["scenario_id"],
            json.dumps(candidate, separators=(",", ":"), sort_keys=True),
            candidate["created_at"],
            "9999-12-31T00:00:00+00:00",
        ),
    )
    runtime = json.loads(_runtime(state))
    runtime["scenario_id"] = candidate["scenario_id"]
    con.execute(
        "INSERT INTO scenario_legs VALUES (?, 'leg1', ?, 1)",
        (
            candidate["scenario_id"],
            json.dumps(runtime, separators=(",", ":"), sort_keys=True),
        ),
    )
    con.commit()
    con.close()


def test_terminal_latest_scenario_is_not_projected_as_waiting(tmp_path, monkeypatch):
    path = _db(tmp_path)
    _insert(path, _candidate("expired-latest"), "expired")
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", path)

    assert desk_data._active_plans_from_store(now=NOW) == {}


def test_projection_selects_latest_genuinely_pending_entry(tmp_path, monkeypatch):
    path = _db(tmp_path)
    older = _candidate("older-valid", created_at=NOW - timedelta(minutes=10))
    latest = _candidate("latest-terminal", created_at=NOW - timedelta(minutes=1))
    _insert(path, older, "armed")
    _insert(path, latest, "invalidated")
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", path)

    plan = desk_data._active_plans_from_store(now=NOW)["BTCUSDT"]

    assert plan["scenario_id"] == "older-valid"
    assert plan["leg_state"] == "armed"
    assert plan["waiting"] is True


def test_wall_clock_expired_waiting_leg_is_not_projected(tmp_path, monkeypatch):
    path = _db(tmp_path)
    stale = _candidate(
        "stale-waiting",
        created_at=NOW - timedelta(hours=2),
        max_wait_seconds=2700.0,
    )
    _insert(path, stale, "waiting")
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", path)

    assert desk_data._active_plans_from_store(now=NOW) == {}


def test_add_only_leg_is_not_a_pending_initial_entry(tmp_path, monkeypatch):
    path = _db(tmp_path)
    _insert(path, _candidate("add-only", role="add"), "waiting")
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", path)

    assert desk_data._active_plans_from_store(now=NOW) == {}


def test_unreadable_leg_state_fails_closed_per_row(tmp_path, monkeypatch):
    path = _db(tmp_path)
    broken = _candidate("broken", symbol="BTCUSDT")
    valid = _candidate("valid", symbol="ETHUSDT")
    _insert(path, broken, "waiting")
    _insert(path, valid, "approaching")
    con = sqlite3.connect(path)
    con.execute(
        "UPDATE scenario_legs SET runtime_json='{broken' WHERE scenario_id='broken'"
    )
    con.commit()
    con.close()
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", path)

    plans = desk_data._active_plans_from_store(now=NOW)

    assert set(plans) == {"ETHUSDT"}


def test_runtime_identity_mismatch_is_not_projected(tmp_path, monkeypatch):
    path = _db(tmp_path)
    _insert(path, _candidate("identity-corrupt"), "waiting")
    con = sqlite3.connect(path)
    runtime = json.loads(
        con.execute(
            "SELECT runtime_json FROM scenario_legs WHERE scenario_id='identity-corrupt'"
        ).fetchone()[0]
    )
    runtime["scenario_id"] = "different-scenario"
    con.execute(
        "UPDATE scenario_legs SET runtime_json=? WHERE scenario_id='identity-corrupt'",
        (json.dumps(runtime, separators=(",", ":"), sort_keys=True),),
    )
    con.commit()
    con.close()
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", path)

    assert desk_data._active_plans_from_store(now=NOW) == {}


def test_unreadable_sibling_leg_does_not_hide_valid_leg_in_same_scenario(
    tmp_path, monkeypatch
):
    path = _db(tmp_path)
    candidate = _candidate("mixed-legs")
    leg2 = json.loads(json.dumps(candidate["legs"][0]))
    leg2["leg_id"] = "leg2"
    leg2["band"] = {"low": 105.0, "high": 106.0, "reference": 105.5}
    candidate["legs"].append(leg2)
    _insert(path, candidate, "waiting")
    runtime = json.loads(_runtime("armed"))
    runtime.update({"scenario_id": "mixed-legs", "leg_id": "leg2"})
    con = sqlite3.connect(path)
    con.execute(
        "UPDATE scenario_legs SET runtime_json='{broken' "
        "WHERE scenario_id='mixed-legs' AND leg_id='leg1'"
    )
    con.execute(
        "INSERT INTO scenario_legs VALUES ('mixed-legs', 'leg2', ?, 1)",
        (json.dumps(runtime, separators=(",", ":"), sort_keys=True),),
    )
    con.commit()
    con.close()
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", path)

    plan = desk_data._active_plans_from_store(now=NOW)["BTCUSDT"]

    assert plan["leg_id"] == "leg2"
    assert plan["entry_low"] == 105.0


def test_all_simultaneously_pending_legs_are_exposed_not_silently_dropped(
    tmp_path, monkeypatch
):
    path = _db(tmp_path)
    candidate = _candidate("two-pending")
    leg2 = json.loads(json.dumps(candidate["legs"][0]))
    leg2["leg_id"] = "leg2"
    leg2["role"] = "leg2"
    leg2["band"] = {"low": 105.0, "high": 106.0, "reference": 105.5}
    candidate["legs"].append(leg2)
    _insert(path, candidate, "approaching")
    runtime = json.loads(_runtime("armed"))
    runtime.update({"scenario_id": "two-pending", "leg_id": "leg2"})
    con = sqlite3.connect(path)
    con.execute(
        "INSERT INTO scenario_legs VALUES ('two-pending', 'leg2', ?, 1)",
        (json.dumps(runtime, separators=(",", ":"), sort_keys=True),),
    )
    con.commit()
    con.close()
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", path)

    plan = desk_data._active_plans_from_store(now=NOW)["BTCUSDT"]

    assert plan["pending_leg_count"] == 2
    assert [leg["leg_id"] for leg in plan["pending_legs"]] == ["leg1", "leg2"]
    assert [leg["entry_low"] for leg in plan["pending_legs"]] == [100.0, 105.0]


def test_ui_renderer_consumes_secondary_pending_legs_and_bands() -> None:
    import scripts.ops.crypto_desk as crypto_desk

    html = crypto_desk._DESK_SHELL_PATH.read_text(encoding="utf-8")
    assert "(j.plan?.pending_legs || []).slice(1)" in html
    # 진입밴드 조립은 U3 이후 두 렌더러(lightweight-charts primitive · 캔버스)가 공유하는
    # watchEntryBands 하나가 소유한다 — pending_legs 전부가 밴드가 되는 계약은 그대로다.
    assert "function watchEntryBands(plan)" in html
    assert "plan.pending_legs && plan.pending_legs.length" in html
    assert "lwcWatch.band.setBands(watchEntryBands(plan))" in html      # lightweight-charts primitive
    assert "for (const band of watchEntryBands(plan))" in html          # 캔버스 폴백
