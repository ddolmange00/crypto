"""매일 00:05 KST 자가발전 리포트 — 집계기 + 발신기 테스트.

검증하는 계약(전부 §0-A/§3-N 계열):

* 집계는 **결정론적**이고 봇 원장의 값을 인용만 한다(재판정 0).
* 빈 원장은 **0 이 아니라 미확인/표본 부족**으로 나온다(거짓 정상 금지).
* KST 달력일 경계(UTC 15:00)에서 하루가 갈린다.
* 텔레그램 본문은 4096 UTF-16 상한을 넘지 않고, 넘칠 때 **절 단위**로 줄이며 생략을 고지한다.
* 발신은 KST일당 **한 번**이고, 그 once-marker 는 런타임과 같은 durable 원장을 쓴다.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _path in (
    PROJECT_ROOT / "scripts" / "analysis",
    PROJECT_ROOT / "scripts" / "ops",
    PROJECT_ROOT / "00_auto_trade" / "src",
):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import daily_self_review as review  # noqa: E402
from auto_trade.observe.us_session import (  # noqa: E402
    kst_calendar_day as shared_kst_calendar_day,
    kst_day_bounds as shared_kst_day_bounds,
)

KST = review.KST
FIXED_NOW = datetime(2026, 9, 5, 0, 5, tzinfo=KST).astimezone(timezone.utc)


# ── 픽스처 원장 (실 스키마의 **사용 컬럼**만 재현) ─────────────────────────────────


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    return connection


def _make_runtime(data_dir: Path, fills=()) -> Path:
    path = data_dir / "runtime.sqlite3"
    connection = _connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE shadow_account_fills ("
            " event_id TEXT PRIMARY KEY, position_id TEXT, action TEXT, quantity REAL,"
            " observed_at TEXT, fill_risk_drift REAL, slippage_bps REAL)"
        )
        connection.executemany(
            "INSERT INTO shadow_account_fills VALUES (?,?,?,?,?,?,?)",
            [
                (
                    f"f{index}",
                    row[4] if len(row) > 4 else f"p{index}",
                    row[0],
                    row[5] if len(row) > 5 else 1.0,
                    row[1],
                    row[2],
                    row[3],
                )
                for index, row in enumerate(fills)
            ],
        )
    connection.close()
    return path


def _make_learning(data_dir: Path, *, exits=(), decisions=(), contexts=()) -> Path:
    path = data_dir / "learning.sqlite3"
    connection = _connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE exit_reviews ("
            " position_id TEXT PRIMARY KEY, symbol TEXT, closed_at TEXT, reviewed_at TEXT,"
            " verdict TEXT, regret_kind TEXT, realized_net_r REAL, markout_final_r REAL,"
            " payload_json TEXT, visible_at TEXT)"
        )
        connection.execute(
            "CREATE TABLE manage_decisions ("
            " decision_id TEXT PRIMARY KEY, position_id TEXT, observed_at TEXT,"
            " available_at TEXT, payload_digest TEXT, record_json TEXT, seq INTEGER)"
        )
        connection.execute(
            "CREATE TABLE decision_contexts ("
            " decision_id TEXT PRIMARY KEY, schema_version INTEGER, available_at TEXT,"
            " context_digest TEXT, context_json TEXT, context_encoding TEXT,"
            " context_skeleton BLOB)"
        )
        for index, (closed_at, net_r, payload) in enumerate(exits):
            connection.execute(
                "INSERT INTO exit_reviews VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    f"p{index}", "BTCUSDT", closed_at, closed_at,
                    payload.get("verdict", "acceptable"),
                    payload.get("regret_kind", "none"),
                    net_r, None, json.dumps(payload, ensure_ascii=False), None,
                ),
            )
        for index, (observed_at, situation, action) in enumerate(decisions):
            connection.execute(
                "INSERT INTO manage_decisions VALUES (?,?,?,?,?,?,?)",
                (
                    f"d{index}", f"p{index}", observed_at, observed_at, "digest",
                    json.dumps({"situation": situation, "action": action}), index,
                ),
            )
        for entry in contexts:
            decision_id, policy_version, compress = entry[:3]
            # optional 4th element: firing_facts (situation + evidence_refs) — the census the
            # invalidation-basis section reads
            firing_facts = entry[3] if len(entry) > 3 else []
            payload = json.dumps(
                {
                    "decision_id": decision_id,
                    "policy_version": policy_version,
                    "firing_facts": list(firing_facts),
                },
                sort_keys=True, separators=(",", ":"),
            )
            if compress:
                connection.execute(
                    "INSERT INTO decision_contexts VALUES (?,?,?,?,?,?,?)",
                    (decision_id, 1, "", "d", "", "blob-zlib-v1",
                     zlib.compress(payload.encode("utf-8"), 6)),
                )
            else:
                connection.execute(
                    "INSERT INTO decision_contexts VALUES (?,?,?,?,?,?,?)",
                    (decision_id, 1, "", "d", payload, None, None),
                )
    connection.close()
    return path


def _make_risk(data_dir: Path, rows=()) -> Path:
    path = data_dir / "risk_decisions.sqlite3"
    connection = _connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE risk_decisions ("
            " seq INTEGER PRIMARY KEY AUTOINCREMENT, lane TEXT, verdict TEXT, strategy_id TEXT,"
            " evaluated_at REAL, reasons_json TEXT, sizing_outcome TEXT, intent_id TEXT,"
            " decision_id TEXT, scenario_id TEXT)"
        )
        connection.executemany(
            "INSERT INTO risk_decisions (lane, verdict, strategy_id, evaluated_at, "
            "reasons_json, sizing_outcome, intent_id, decision_id, scenario_id) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            [
                (
                    row[0], row[1], row[2], row[3].timestamp(),
                    json.dumps(list(row[4])), row[5],
                    row[6] if len(row) > 6 else f"intent-{index}",
                    row[8] if len(row) > 8 else f"decision-{index}",
                    row[7] if len(row) > 7 else f"scenario-{index}",
                )
                for index, row in enumerate(rows)
            ],
        )
    connection.close()
    return path


def _make_snapshots(data_dir: Path, rows=()) -> Path:
    path = data_dir / "observation_snapshots.sqlite3"
    connection = _connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE observation_snapshots ("
            " seq INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, observed_at REAL,"
            " captured_at REAL, frame_id TEXT, mark_price REAL, data_health TEXT,"
            " regime TEXT, overlays TEXT, condition_evidence TEXT, condition_revision INTEGER,"
            " level_book_quality TEXT, levels_json TEXT, index_price REAL, obi_json TEXT,"
            " tick_as_of REAL, market_view_json TEXT)"
        )
        connection.executemany(
            "INSERT INTO observation_snapshots (symbol, observed_at, captured_at, frame_id,"
            " mark_price, data_health, regime, overlays, condition_evidence,"
            " condition_revision, level_book_quality, levels_json, index_price, obi_json,"
            " tick_as_of, market_view_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (symbol, moment.timestamp(), moment.timestamp(), "frame", 100.0, health,
                 "TREND", "[]", "{}", 1, "usable", "{}", None, None, None,
                 None if view is None else json.dumps(view))
                for symbol, moment, health, view in rows
            ],
        )
    connection.close()
    return path


def _make_scans(data_dir: Path, rows=()) -> Path:
    path = data_dir / "scan_dispositions.sqlite3"
    connection = _connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE scan_dispositions ("
            " seq INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, strategy_id TEXT, side TEXT,"
            " disposition TEXT, reason TEXT, opinion_fired INTEGER,"
            " first_event_time REAL, last_event_time REAL, near_miss_json TEXT,"
            " near_miss_margin_json TEXT, first_opinion_id TEXT, first_scenario_id TEXT,"
            " observation_count INTEGER)"
        )
        # rows: (strategy, disposition, fired, moment[, near_miss[, near_miss_margin]]) — near_miss
        # is the run's {detector: {reason: frames}} counter map (2026-09-06 census column) and
        # near_miss_margin its {detector: {reason: {bin: frames}}} sibling (2026-09-07); both NULL
        # when absent.
        connection.executemany(
            "INSERT INTO scan_dispositions (symbol, strategy_id, side, disposition, reason,"
            " opinion_fired, first_event_time, last_event_time, near_miss_json,"
            " near_miss_margin_json, first_opinion_id, first_scenario_id, observation_count) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                ("BTCUSDT", row[0], "long", row[1], "r", int(row[2]),
                 row[3].timestamp(), row[3].timestamp(),
                 json.dumps(row[4]) if len(row) > 4 and row[4] else None,
                 json.dumps(row[5]) if len(row) > 5 and row[5] else None,
                 row[6] if len(row) > 6 else None,
                 row[7] if len(row) > 7 else None,
                 row[8] if len(row) > 8 else 1)
                for row in rows
            ],
        )
    connection.close()
    return path


def _make_watch(data_dir: Path, rows=()) -> Path:
    """``watch_dispositions.sqlite3`` — the 05 watch-lane held-verdict census
    (``learn/watch_disposition``): one row per (hour bucket, scenario, leg, stage, code)."""
    path = data_dir / "watch_dispositions.sqlite3"
    connection = _connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE watch_dispositions ("
            " bucket_start REAL, scenario_id TEXT, leg_id TEXT, symbol TEXT, strategy_id TEXT,"
            " side TEXT, stage TEXT, code TEXT, count INTEGER, first_at REAL, last_at REAL,"
            " PRIMARY KEY (bucket_start, scenario_id, leg_id, stage, code))"
        )
        connection.executemany(
            "INSERT INTO watch_dispositions (bucket_start, scenario_id, leg_id, symbol,"
            " strategy_id, side, stage, code, count, first_at, last_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                (bucket.timestamp(), scenario, "leg1", symbol, strategy, side, stage, code,
                 count, bucket.timestamp(), bucket.timestamp() + 3000.0)
                for bucket, scenario, symbol, strategy, side, stage, code, count in rows
            ],
        )
    connection.close()
    return path


def _make_observations(data_dir: Path, stamps=()) -> Path:
    path = data_dir / "observations.sqlite3"
    connection = _connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE flow_observations ("
            " seq INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, observed_at REAL)"
        )
        connection.executemany(
            "INSERT INTO flow_observations (symbol, observed_at) VALUES (?,?)",
            [("BTCUSDT", moment.timestamp()) for moment in stamps],
        )
    connection.close()
    return path


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text)


@pytest.fixture()
def populated(tmp_path: Path) -> Path:
    """2026-09-04(KST) 하루치를 담은 원장 묶음."""
    data_dir = tmp_path / "auto_trade_runtime"
    data_dir.mkdir()
    # KST 09-04 = UTC 09-03T15:00 ~ 09-04T15:00
    _make_runtime(data_dir, fills=[
        ("entry", "2026-09-04T01:00:00+00:00", 1.05, 2.0, "p1", 1.0),
        ("entry", "2026-09-04T02:00:00+00:00", 1.25, 6.0, "p2", 1.0),
        ("add", "2026-09-04T03:00:00+00:00", 1.15, 4.0, "p1", 0.5),
        ("reduce", "2026-09-04T04:00:00+00:00", None, 3.0, "p1", 0.3),
        ("protect", "2026-09-04T05:00:00+00:00", None, 5.0, "p2", 1.0),
        # 창 밖(KST 09-05) — 세어지면 안 된다
        ("entry", "2026-09-04T16:00:00+00:00", 9.0, 99.0, "p3", 1.0),
    ])
    _make_learning(
        data_dir,
        exits=[
            ("2026-09-04T01:30:00+00:00", 2.0,
             {"exit_channel": "take_profit", "cell_strategy_id": "B_breakout_day",
              "capture_ratio": 0.8, "peak_favorable_r": 2.5, "mae_r": 0.25,
              "review_code_digest": "review-v1", "holding_seconds": 3600.0}),
            ("2026-09-04T02:30:00+00:00", -1.0,
             {"exit_channel": "stop", "cell_strategy_id": "B_breakout_day",
              "capture_ratio": -162.0, "peak_favorable_r": 1.0 / 162.0,
              "review_code_digest": "review-v1", "holding_seconds": 1200.0}),
            ("2026-09-04T03:30:00+00:00", -0.5,
             {"exit_channel": "stop", "cell_strategy_id": "A5_htf_day_pullback",
              "capture_ratio": -0.1, "peak_favorable_r": 5.0,
              "review_code_digest": "review-v1", "holding_seconds": 900.0}),
            # 창 밖
            ("2026-09-04T16:30:00+00:00", 5.0, {"exit_channel": "take_profit"}),
        ],
        decisions=[
            ("2026-09-04T01:00:00+00:00", "trend_alive", "hold"),
            ("2026-09-04T01:00:05+00:00", "trend_alive", "hold"),
            ("2026-09-04T01:00:10+00:00", "trend_alive", "hold"),
            ("2026-09-04T02:00:00+00:00", "tp1_reached", "partial_exit"),
        ],
        contexts=[
            ("d0", "manage:resolve:v4", False),
            # 무효화 판정 기저 census: mark 폴백 2 · 닫힌봉 확정 1 (발화 사실 단위)
            ("d1", "manage:resolve:v5", True, [
                {"situation": "structural_invalidation", "observed_at": "2026-09-04T01:00:05+00:00",
                 "evidence_refs": ["mark:100.0", "invalidation:99.0", "closed_confirmed:None",
                                   "decisive:None", "held:None"]},
            ]),
            ("d2", "manage:resolve:v5", True, [
                {"situation": "structural_invalidation", "observed_at": "2026-09-04T01:00:10+00:00",
                 "evidence_refs": ["mark:100.0", "invalidation:99.0", "closed_confirmed:True",
                                   "decisive:True", "held:True"]},
                {"situation": "trend_alive", "observed_at": "2026-09-04T01:00:10+00:00",
                 "evidence_refs": ["frame:x"]},
            ]),
            ("d3", "manage:resolve:v5", False, [
                {"situation": "structural_invalidation", "observed_at": "2026-09-04T02:00:00+00:00",
                 "evidence_refs": ["closed_confirmed:None"]},
            ]),
        ],
    )
    _make_risk(data_dir, rows=[
        ("entry", "allowed", "B_breakout_day", _utc("2026-09-04T01:00:00+00:00"), (),
         "resolved", "intent-repeat", "scenario-repeat"),
        ("entry", "deny", "B_breakout_day", _utc("2026-09-04T01:10:00+00:00"),
         ("reward_to_risk_below_floor",), None, "intent-repeat", "scenario-repeat"),
        ("entry", "deny", "A5_htf_day_pullback", _utc("2026-09-04T01:20:00+00:00"),
         ("margin_capacity_exhausted",), "margin_capacity_exhausted"),
        ("entry", "deny", "A5_htf_day_pullback", _utc("2026-09-04T01:30:00+00:00"),
         ("size_below_economic_floor",), "size_below_economic_floor"),
        ("add", "deny", "B_breakout_day", _utc("2026-09-04T02:00:00+00:00"),
         ("no_addable_quantity", "risk_capacity_exhausted"), "no_addable_quantity"),
        # 창 밖
        ("entry", "deny", "B_breakout_day", _utc("2026-09-04T16:00:00+00:00"),
         ("reward_to_risk_below_floor",), None),
    ])
    _make_snapshots(data_dir, rows=[
        ("BTCUSDT", _utc("2026-09-04T01:00:00+00:00"), "healthy",
         {"btc_bias": "up", "inputs_active": True, "anchor_symbol": "BTCUSDT",
          "rs_rank": {"ETHUSDT": 1, "SOLUSDT": 2}, "reasons": []}),
        ("BTCUSDT", _utc("2026-09-04T01:00:30+00:00"), "healthy",
         {"btc_bias": "neutral", "inputs_active": False, "anchor_symbol": "BTCUSDT",
          "rs_rank": {}, "reasons": ["anchor_regime_range"]}),
        ("ETHUSDT", _utc("2026-09-04T01:01:00+00:00"), "degraded", None),
    ])
    _make_scans(data_dir, rows=[
        ("B_breakout_day", "candidate", True, _utc("2026-09-04T01:00:00+00:00"),
         None, None, "opinion-b1", "scenario-b1"),
        # near-miss census(2026-09-06): run 별 {detector: {첫 실패 가드: 프레임 수}} — 두 run 이 합산된다
        ("B_breakout_day", "abstain", False, _utc("2026-09-04T01:05:00+00:00"),
         {"breakout_acceptance": {"no_accepted_break": 40, "acceptance_quality_below_min": 5},
          "breakout_flow_quality": {"no_accepted_break": 40, "uninstrumented": 2}},
         # 마진 census(2026-09-07): 다이얼이 있는 가드만 — 위 5 프레임의 문턱 대비 거리 분포.
         # ``no_accepted_break``(패턴 전제)·``uninstrumented`` 는 다이얼이 없어 여기 없다.
         {"breakout_acceptance":
          {"acceptance_quality_below_min": {"0.95-1.00": 2, "0.80-0.95": 2, "0.50-0.80": 1}}}),
        ("B_breakout_day", "abstain", False, _utc("2026-09-04T01:20:00+00:00"),
         {"breakout_acceptance": {"no_accepted_break": 10}}),
        ("L4_scalp3m_mr_scalp", "candidate", True, _utc("2026-09-04T01:10:00+00:00"),
         None, None, "opinion-l1", "scenario-l1"),
        ("L4_scalp3m_mr_scalp", "candidate", True, _utc("2026-09-04T01:15:00+00:00"),
         None, None, "opinion-l2", "scenario-l1"),
        # 03 fired, but 04 did not materialize a scenario.
        ("B_breakout_day", "defer", True, _utc("2026-09-04T01:25:00+00:00"),
         None, None, "opinion-b2", None),
    ])
    _make_watch(data_dir, rows=[
        # 05 watch 레인 보류 census — 창 안 두 시간버킷(09-04 01:00Z·02:00Z = KST 10·11시)
        (_utc("2026-09-04T01:00:00+00:00"), "scn-xrp", "XRPUSDT", "A6_breakdown_short_swing",
         "long", "gate", "allocation:zero_weight", 720),
        (_utc("2026-09-04T02:00:00+00:00"), "scn-xrp", "XRPUSDT", "A6_breakdown_short_swing",
         "long", "gate", "allocation:zero_weight", 540),
        (_utc("2026-09-04T02:00:00+00:00"), "scn-sol", "SOLUSDT", "B_breakout_day",
         "long", "gate", "allocation:capital_exhausted", 12),
        (_utc("2026-09-04T02:00:00+00:00"), "scn-xrp", "XRPUSDT", "A6_breakdown_short_swing",
         "long", "watch", "quarter_boundary_cooloff", 4),
        # 깔때기 EVENT/NOOP(2026-09-06): approached 1 · armed 3 · intent 1 · waiting 40 (틱 단위)
        (_utc("2026-09-04T01:00:00+00:00"), "scn-xrp", "XRPUSDT", "A6_breakdown_short_swing",
         "long", "event", "leg_approached", 1),
        (_utc("2026-09-04T01:00:00+00:00"), "scn-xrp", "XRPUSDT", "A6_breakdown_short_swing",
         "long", "event", "leg_armed", 3),
        (_utc("2026-09-04T02:00:00+00:00"), "scn-xrp", "XRPUSDT", "A6_breakdown_short_swing",
         "long", "event", "intent_emitted", 1),
        (_utc("2026-09-04T01:00:00+00:00"), "scn-xrp", "XRPUSDT", "A6_breakdown_short_swing",
         "long", "noop", "waiting_for_approach", 40),
        # 창 밖(KST 09-05) — 세어지면 안 된다
        (_utc("2026-09-04T16:00:00+00:00"), "scn-xrp", "XRPUSDT", "A6_breakdown_short_swing",
         "long", "gate", "allocation:zero_weight", 999),
    ])
    _make_observations(data_dir, stamps=[
        _utc("2026-09-03T15:00:00+00:00"),
        _utc("2026-09-03T15:00:30+00:00"),
        _utc("2026-09-03T15:01:00+00:00"),
        # 1시간 공백 = 중앙값(30s)의 5배 초과 → 갭 1회
        _utc("2026-09-03T16:01:00+00:00"),
        _utc("2026-09-03T16:01:30+00:00"),
    ])
    return data_dir


def _report(data_dir: Path, day: str = "2026-09-04") -> dict:
    return review.build_report(
        kst_day=date.fromisoformat(day), data_dir=data_dir, generated_at=FIXED_NOW
    )


# ── 집계 계약 ────────────────────────────────────────────────────────────────────


def test_report_is_deterministic_for_the_same_ledger(populated: Path) -> None:
    """같은 원장 → 같은 리포트. 시각만 주입하면 바이트 동일이어야 한다."""
    assert _report(populated) == _report(populated)


def test_outcomes_quote_the_ledger_and_define_payoff_honestly(populated: Path) -> None:
    outcomes = _report(populated)["outcomes"]
    assert outcomes["available"] is True
    assert outcomes["closes"] == 3          # 창 밖 1건은 빠진다
    assert outcomes["wins"] == 1 and outcomes["losses"] == 2
    assert outcomes["win_rate"] == pytest.approx(1 / 3)
    # 집계기는 표시용으로 소수 6자리에 반올림한다 — 상대 허용오차 대신 그 자릿수의 절대 허용오차로 비교.
    assert outcomes["expected_r"] == pytest.approx(0.5 / 3, abs=1e-6)
    assert outcomes["sum_net_r"] == pytest.approx(0.5)
    # payoff = 평균이익 2.0 / |평균손실 -0.75|
    assert outcomes["payoff"] == pytest.approx(2.0 / 0.75)
    assert outcomes["payoff_reason"] is None
    # 반개구간 버킷: -1.0 은 [-1,-0.5) 에 들어간다(<-1 이 아니다)
    assert outcomes["r_distribution"]["[-1,-0.5)"] == 1
    assert outcomes["r_distribution"]["[-0.5,0)"] == 1
    assert outcomes["r_distribution"][">=2"] == 1
    assert outcomes["r_distribution"]["<-1"] == 0
    assert outcomes["mae_r"] == {
        "n": 1,
        "missing": 2,
        "field_absent": 2,
        "median": pytest.approx(0.25),
        "minimum": pytest.approx(0.25),
        "maximum": pytest.approx(0.25),
        "unit": "EntryR",
        "missing_policy": "preserve_as_missing_never_zero_fill",
    }
    capture = outcomes["capture_ratio"]
    assert capture["n"] == 3 and capture["missing"] == 0
    assert capture["minimum"] == pytest.approx(-162.0)
    assert capture["negative"] == 2 and capture["below_minus_one"] == 1
    assert capture["formula_mismatches"] == 0
    assert capture["negative_causes"] == [
        {"code": "negative_realized_net_r_over_positive_peak", "count": 2}
    ]
    assert capture["definition"] == {
        "policy_version": "capture_ratio.v1",
        "introduced_on": "2026-07-26",
        "numerator": "realized_net_r",
        "numerator_unit": "EntryR",
        "denominator": "peak_favorable_r_when_positive",
        "denominator_unit": "EntryR",
        "result_unit": "ratio",
        "negative_policy": "preserve_unclamped",
        "policy_cohort_field": "review_code_digest",
    }
    assert capture["policy_versions"] == [{"code": "review-v1", "count": 3}]


def test_payoff_is_none_with_a_reason_when_there_is_no_loss(tmp_path: Path) -> None:
    """분모가 없으면 0 이 아니라 **미정의**다."""
    data_dir = tmp_path / "runtime"
    data_dir.mkdir()
    _make_learning(data_dir, exits=[("2026-09-04T01:00:00+00:00", 1.0, {})])
    outcomes = _report(data_dir)["outcomes"]
    assert outcomes["payoff"] is None
    assert "손실 표본 0" in outcomes["payoff_reason"]


def test_fill_drift_median_covers_only_entry_and_add(populated: Path) -> None:
    drift = _report(populated)["fills"]["fill_risk_drift"]
    assert drift["n"] == 3                       # entry 2 + add 1 (창 밖 제외)
    assert drift["median"] == pytest.approx(1.15)
    assert drift["max"] == pytest.approx(1.25)


def test_fills_separate_actions_partial_closes_and_full_position_closes(
    populated: Path,
) -> None:
    fills = _report(populated)["fills"]
    assert (fills["entries"], fills["adds"], fills["closing_fills"]) == (2, 1, 2)
    assert (
        fills["partial_closing_fills"],
        fills["full_closing_fills"],
        fills["positions_closed"],
        fills["partially_closed_open_positions"],
        fills["unclassified_closing_fills"],
    ) == (1, 1, 1, 1, 0)


def test_kst_day_boundary_splits_at_utc_1500(tmp_path: Path) -> None:
    """UTC 15:00 이 KST 달력일의 경계다 — 같은 UTC 날짜가 두 KST 일로 갈린다."""
    data_dir = tmp_path / "runtime"
    data_dir.mkdir()
    _make_learning(data_dir, exits=[
        ("2026-09-04T14:59:59+00:00", 1.0, {}),   # KST 09-04 23:59:59
        ("2026-09-04T15:00:00+00:00", -1.0, {}),  # KST 09-05 00:00:00
    ])
    assert _report(data_dir, "2026-09-04")["outcomes"]["closes"] == 1
    assert _report(data_dir, "2026-09-05")["outcomes"]["closes"] == 1
    start, end = review.kst_day_bounds(date(2026, 9, 4))
    assert review.kst_day_bounds is shared_kst_day_bounds
    assert start == _utc("2026-09-03T15:00:00+00:00")
    assert end == _utc("2026-09-04T15:00:00+00:00")
    assert review.previous_kst_day(_utc("2026-09-04T15:05:00+00:00")) == (
        shared_kst_calendar_day(_utc("2026-09-04T15:05:00+00:00")) - timedelta(days=1)
    )


def test_deny_census_carries_the_new_reason_codes(populated: Path) -> None:
    risk = _report(populated)["risk_census"]
    codes = {item["code"]: item["count"] for item in risk["deny_reasons"]}
    assert codes["reward_to_risk_below_floor"] == 1
    assert codes["margin_capacity_exhausted"] == 1
    assert codes["size_below_economic_floor"] == 1
    assert risk["entry_allowed"] == 1 and risk["entry_deny"] == 3
    assert risk["add_deny"] == 1
    # 다중 사유 행은 사유마다 센다 — 그래서 사유 합 > deny 행 수일 수 있다
    assert risk["deny_reason_total"] == 5
    assert "margin_capacity_exhausted" in risk["census_note"]
    assert (risk["evaluations"], risk["unique_intents"], risk["redecisions"]) == (5, 4, 1)
    assert risk["unique_decisions"] == 5


def test_market_view_defers_are_read_from_the_watch_census_inside_the_window(populated: Path) -> None:
    """2026-09-06: 05 watch 의 후보별 보류 건수는 ``watch_dispositions.sqlite3`` 에서 읽는다 —
    유일한 armed 레그가 3.5h 동안 게이트에 보류된 것을 어떤 표면도 못 봤던 구멍의 소비자 측.
    창 밖 버킷(999)은 세지 않고, gate 와 watch 단계를 섞지 않는다.

    S07: 보류 코드는 ``allocation:*`` 로 바뀌었지만 census 배관은 **코드 무관**이다(코드는 데이터
    이지 리터럴이 아니다) — 그 성질을 여기서 같이 잠근다."""
    view = _report(populated)["market_view"]
    assert view["with_market_view"] == 2 and view["without_market_view"] == 1
    assert view["inputs_active"] == 1
    assert view["inputs_active_rate"] == pytest.approx(0.5)
    defers = view["candidate_defer_counts"]
    assert defers["available"] is True
    assert defers["rows"] == 8  # 4 보류 + 4 깔때기(event/noop) 행
    assert defers["gate_holds"] == [
        {"code": "allocation:zero_weight", "count": 1260},
        {"code": "allocation:capital_exhausted", "count": 12},
    ]
    assert defers["watch_defers"] == [{"code": "quarter_boundary_cooloff", "count": 4}]
    assert defers["held_candidates"][0] == {
        "symbol": "XRPUSDT", "side": "long", "strategy_id": "A6_breakdown_short_swing",
        "code": "allocation:zero_weight", "count": 1260,
    }


def test_missing_watch_census_is_reported_as_unrecorded_not_zero(tmp_path: Path) -> None:
    """원장 파일이 없으면(census 코드 이전 가동분) 0 이 아니라 부재다."""
    data_dir = tmp_path / "auto_trade_runtime"
    data_dir.mkdir()
    _make_snapshots(data_dir, rows=[
        ("BTCUSDT", _utc("2026-09-04T01:00:00+00:00"), "healthy",
         {"btc_bias": "up", "inputs_active": True, "anchor_symbol": "BTCUSDT",
          "rs_rank": {"ETHUSDT": 1, "SOLUSDT": 2}, "reasons": []}),
    ])
    defers = _report(data_dir)["market_view"]["candidate_defer_counts"]
    assert defers["available"] is False
    assert "watch_dispositions.sqlite3 없음" in defers["reason"]
    assert "0건이 아니다" in defers["reason"]


def test_allocation_holds_with_zero_entry_evaluations_surface_as_an_owner_decision(
    populated: Path,
) -> None:
    """06 진입 판정이 0 인 창에서 gate 가 배분으로 보류한 틱이 있으면 규칙 자동 변경이 아니라
    대표님 판정 후보로만 올린다.

    S07: 규칙은 리터럴 코드 하나가 아니라 ``allocation:`` **접두**로 센다 — 배분 사유가 늘어도
    census 가 따라오고, 코드 하나를 세던 구판이 개명 한 번에 조용히 0 이 되던 취약점을 없앤다.
    """
    report = _report(populated)
    # populated 는 06 진입 판정이 있으므로(allowed 1·deny 3) 규칙이 발화하지 않는다.
    assert not any("allocation:*" in item["rule"] for item in report["next_adjustments"]["items"])
    fired = review.next_adjustments(
        {**report, "risk_census": {**report["risk_census"], "entry_allowed": 0, "entry_deny": 0}},
        thresholds=report["thresholds"],
    )
    hit = [item for item in fired["items"] if "allocation:*" in item["rule"]]
    assert len(hit) == 1
    # 두 배분 코드가 모두 합산된다(zero_weight 1260 + capital_exhausted 12).
    assert hit[0]["measured"]["allocation_hold_ticks"] == 1272
    assert hit[0]["measured"]["entry_evaluations"] == 0
    assert "공동 배분" in hit[0]["candidate"]


def test_manage_hold_ratio_and_policy_version_cohort(populated: Path) -> None:
    manage = _report(populated)["manage"]
    assert manage["decisions"] == 4
    assert manage["holds"] == 3 and manage["acted"] == 1
    assert manage["hold_ratio"] == pytest.approx(0.75)
    cohorts = {item["code"]: item["count"] for item in manage["policy_versions"]["cohorts"]}
    # plain 1건 + zlib skeleton 2건 + plain 1건 — 압축 여부와 무관하게 읽힌다
    assert cohorts == {"manage:resolve:v4": 1, "manage:resolve:v5": 3}


def test_weapons_split_active_from_passive(populated: Path) -> None:
    """PASSIVE 무기를 ACTIVE 와 같은 표에 섞으면 거짓 열위로 읽힌다 — 분리 확인."""
    weapons = _report(populated)["weapons"]
    assert weapons["available"] is True
    buckets = {
        item["strategy_id"]: item["state"]
        for item in weapons["active"] + weapons["passive"] + weapons["other"]
    }
    assert set(buckets) == {"B_breakout_day", "L4_scalp3m_mr_scalp"}
    # 상태 축이 붙지 않는 환경(매니페스트 임포트 실패)에서는 'other' 로 모이며 미확인이 된다
    if buckets["B_breakout_day"] != "미확인":
        assert buckets["B_breakout_day"] == "ACTIVE"
        assert buckets["L4_scalp3m_mr_scalp"] == "PASSIVE_OBSERVE"
        assert [item["strategy_id"] for item in weapons["passive"]] == ["L4_scalp3m_mr_scalp"]
    assert (
        weapons["opinion_firings"],
        weapons["materializations"],
        weapons["unique_scenarios"],
        weapons["unique_opinions"],
    ) == (4, 3, 2, 4)
    funnel = _report(populated)["decision_funnel"]
    assert (
        funnel["opinion_firings"],
        funnel["materializations"],
        funnel["unique_scenarios"],
        funnel["risk_evaluations"],
        funnel["unique_intents"],
        funnel["redecisions"],
    ) == (4, 3, 2, 5, 4, 1)


def test_uptime_gap_threshold_is_derived_from_the_median_interval(populated: Path) -> None:
    """갭 임계는 고정 상수가 아니라 그 날 간격 중앙값의 배수다(직관 하드코딩 금지)."""
    uptime = _report(populated)["uptime"]
    assert uptime["interval_median_seconds"] == pytest.approx(30.0)
    assert uptime["gap_threshold_seconds"] == pytest.approx(150.0)
    assert uptime["gap_count"] == 1
    assert uptime["gap_max_seconds"] == pytest.approx(3600.0)
    # 마지막 관측 이후 창 끝까지의 침묵도 정지 시간에 들어간다
    assert uptime["trailing_silence_seconds"] > 0
    assert 0.0 < uptime["coverage"] < 1.0


# ── 빈/부재 원장 = 미확인 (0 으로 위장하지 않는다) ────────────────────────────────


def test_missing_ledgers_name_the_file_instead_of_faking_zero(tmp_path: Path) -> None:
    empty = tmp_path / "nothing"
    empty.mkdir()
    report = _report(empty)
    assert report["outcomes"]["available"] is False
    assert "learning.sqlite3" in report["outcomes"]["reason"]
    assert report["risk_census"]["available"] is False
    assert "risk_decisions.sqlite3" in report["risk_census"]["reason"]
    assert set(report["unavailable_sections"]) >= {
        "fills", "outcomes", "risk_census", "manage", "weapons", "uptime"
    }


def test_empty_ledger_reports_sample_shortage_not_a_verdict(tmp_path: Path) -> None:
    data_dir = tmp_path / "runtime"
    data_dir.mkdir()
    _make_learning(data_dir)
    report = _report(data_dir)
    sufficiency = report["sample_sufficiency"]
    assert sufficiency["available"] is True
    assert sufficiency["insufficient"] is True
    assert sufficiency["label"] == "표본 부족"
    assert sufficiency["days_with_closes"] == 0
    # 승률은 0% 가 아니라 **미정의**여야 한다
    assert report["outcomes"]["win_rate"] is None
    assert report["outcomes"]["expected_r"] is None
    assert "표본 부족" in review.render_korean(report)


def test_sample_sufficiency_needs_two_full_weeks(tmp_path: Path) -> None:
    data_dir = tmp_path / "runtime"
    data_dir.mkdir()
    exits = [
        ((datetime(2026, 9, 4, 1, tzinfo=timezone.utc) - timedelta(days=offset)).isoformat(),
         0.5, {})
        for offset in range(review.SAMPLE_SUFFICIENCY_DAYS)
    ]
    _make_learning(data_dir, exits=exits)
    sufficiency = _report(data_dir)["sample_sufficiency"]
    assert sufficiency["days_with_closes"] == review.SAMPLE_SUFFICIENCY_DAYS
    assert sufficiency["insufficient"] is False
    assert sufficiency["label"] == "표본 충족"


def test_calendar_day_denominator_includes_no_trade_days(tmp_path: Path) -> None:
    data_dir = tmp_path / "runtime"
    data_dir.mkdir()
    _make_learning(data_dir, exits=[
        ("2026-08-21T16:00:00+00:00", 1.0, {}),  # KST 08-22: window first day
        ("2026-09-04T01:00:00+00:00", -0.3, {}),
    ])

    sufficiency = _report(data_dir)["sample_sufficiency"]

    assert sufficiency["calendar_days"] == review.SAMPLE_SUFFICIENCY_DAYS
    assert sufficiency["days_with_closes"] == 2
    assert sufficiency["days_without_closes"] == 12
    assert sufficiency["closes_per_calendar_day"] == pytest.approx(2 / 14)
    assert sufficiency["sum_net_r"] == pytest.approx(0.7)
    assert sufficiency["mean_net_r_per_calendar_day"] == pytest.approx(0.7 / 14)


# ── 조정 후보 = 제안일 뿐 (자동 적용 없음) ───────────────────────────────────────


def test_next_adjustments_propose_but_never_apply(populated: Path) -> None:
    adjustments = _report(populated)["next_adjustments"]
    assert adjustments["auto_applied"] is False
    rules = " ".join(item["rule"] for item in adjustments["items"])
    assert "drift" in rules or "RR" in rules or "deny" in rules
    for item in adjustments["items"]:
        assert item["measured"]           # 규칙은 언제나 실측 숫자를 동반한다
        assert item["sample_insufficient"] is True   # 하루치 = 2주 미만


def test_drift_rule_fires_only_above_the_threshold(populated: Path) -> None:
    hot = review.build_report(
        kst_day=date(2026, 9, 4), data_dir=populated,
        thresholds={"drift_median": 1.0}, generated_at=FIXED_NOW,
    )
    cold = review.build_report(
        kst_day=date(2026, 9, 4), data_dir=populated,
        thresholds={"drift_median": 5.0}, generated_at=FIXED_NOW,
    )

    def drift_rules(report: dict) -> list[dict]:
        return [
            item for item in report["next_adjustments"]["items"]
            if "drift" in item["rule"]
        ]

    assert len(drift_rules(hot)) == 1
    assert drift_rules(cold) == []


# ── 텔레그램 요약 ───────────────────────────────────────────────────────────────


def test_summary_fits_the_telegram_ceiling(populated: Path) -> None:
    text = review.render_korean(_report(populated))
    assert review.utf16_units(text) <= review.TELEGRAM_MAX_UTF16
    assert "자가발전 리포트" in text
    assert "생략" not in text  # 정상 하루치는 통째로 들어간다


def test_summary_drops_whole_sections_and_announces_the_omission(populated: Path) -> None:
    """상한을 넘으면 **문자열 중간을 자르지 않고** 절을 통째로 빼고 몇 개인지 고지한다."""
    report = _report(populated)
    text = review.render_korean(report, limit=320)
    assert review.utf16_units(text) <= 320
    assert "생략 — 전문은 JSON" in text
    # 가장 중요한 머리 절(날짜 + 표본 라벨)은 살아남는다
    assert "자가발전 리포트" in text
    # 잘린 표가 남지 않는다 — 살아남은 절은 전부 온전하다
    assert "…(" in text


def test_summary_says_unknown_instead_of_a_number_it_does_not_have(tmp_path: Path) -> None:
    empty = tmp_path / "nothing"
    empty.mkdir()
    text = review.render_korean(_report(empty))
    assert "미확인" in text


# ── 발신기 (once-marker · HTML 이스케이프 · 스케줄) ─────────────────────────────


@pytest.fixture()
def notifier(monkeypatch):
    import daily_retro_notify as notify

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token-not-real")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    sent: list[str] = []
    monkeypatch.setattr(
        notify, "_send", lambda text, *, token, chat_id: (sent.append(text), (True, None))[1]
    )
    return notify, sent


def test_report_is_sent_once_per_kst_day(populated: Path, tmp_path: Path, notifier) -> None:
    """같은 KST 일은 두 번 보내지 않는다 — 마커는 **성공한 뒤에만** 기록된다."""
    notify, sent = notifier
    ledger = tmp_path / "notify_sent_once.sqlite3"
    first = notify.deliver(
        date(2026, 9, 4), data_dir=populated, send=True, ledger_path=ledger
    )
    second = notify.deliver(
        date(2026, 9, 4), data_dir=populated, send=True, ledger_path=ledger
    )
    assert first["sent"] is True
    assert second["sent"] is False and "이미 발신됨" in second["reason"]
    assert len(sent) == 1
    # --again 은 마커를 무시한다(수동 재발송)
    again = notify.deliver(
        date(2026, 9, 4), data_dir=populated, send=True, again=True, ledger_path=ledger
    )
    assert again["sent"] is True and len(sent) == 2


def test_a_failed_send_is_not_marked_so_it_retries(populated: Path, tmp_path: Path, monkeypatch) -> None:
    import daily_retro_notify as notify

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token-not-real")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    ledger = tmp_path / "notify_sent_once.sqlite3"
    monkeypatch.setattr(notify, "_send", lambda text, **kw: (False, "Telegram HTTP 500"))
    failed = notify.deliver(date(2026, 9, 4), data_dir=populated, send=True, ledger_path=ledger)
    assert failed["sent"] is False and "발신 실패" in failed["reason"]

    calls: list[str] = []
    monkeypatch.setattr(
        notify, "_send", lambda text, **kw: (calls.append(text), (True, None))[1]
    )
    retried = notify.deliver(date(2026, 9, 4), data_dir=populated, send=True, ledger_path=ledger)
    assert retried["sent"] is True and len(calls) == 1


def test_dry_run_never_sends(populated: Path, tmp_path: Path, notifier) -> None:
    notify, sent = notifier
    result = notify.deliver(
        date(2026, 9, 4), data_dir=populated, send=False,
        ledger_path=tmp_path / "notify_sent_once.sqlite3",
    )
    assert result["sent"] is False and "dry-run" in result["reason"]
    assert sent == []
    assert result["preview"]


def test_missing_credentials_are_a_silent_no_op(populated: Path, tmp_path: Path, monkeypatch) -> None:
    import daily_retro_notify as notify

    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setattr(notify, "_env", lambda key: None)
    result = notify.deliver(
        date(2026, 9, 4), data_dir=populated, send=True,
        ledger_path=tmp_path / "notify_sent_once.sqlite3",
    )
    assert result["sent"] is False
    assert "silent no-op" in result["reason"]


def test_body_is_html_escaped_and_within_the_ceiling(tmp_path: Path) -> None:
    """전송은 parse_mode=HTML — ``<-1`` 버킷 이름이 태그로 읽히면 400(조용한 미발신)이다."""
    import daily_retro_notify as notify

    data_dir = tmp_path / "runtime"
    data_dir.mkdir()
    # -1.5R = 손절보다 나쁜 체결 → ``<-1`` 버킷이 실제로 렌더된다
    _make_learning(data_dir, exits=[("2026-09-04T01:00:00+00:00", -1.5, {})])
    text, report = notify.compose(date(2026, 9, 4), data_dir=data_dir)
    assert report["outcomes"]["r_distribution"]["<-1"] == 1
    assert "&lt;-1" in text
    assert "<" not in text and ">" not in text  # 원문 꺾쇠는 하나도 남지 않는다
    assert review.utf16_units(text) <= review.TELEGRAM_MAX_UTF16


def test_next_report_moment_is_the_next_0005_kst() -> None:
    import daily_retro_notify as notify

    before = datetime(2026, 9, 5, 0, 4, tzinfo=KST).astimezone(timezone.utc)
    after = datetime(2026, 9, 5, 0, 6, tzinfo=KST).astimezone(timezone.utc)
    assert notify.next_report_moment(before).astimezone(KST) == datetime(
        2026, 9, 5, 0, 5, tzinfo=KST
    )
    assert notify.next_report_moment(after).astimezone(KST) == datetime(
        2026, 9, 6, 0, 5, tzinfo=KST
    )


def test_default_target_day_is_yesterday_kst() -> None:
    """00:05 KST 실행이 '방금 끝난 하루'를 집계해야 한다."""
    now = datetime(2026, 9, 5, 0, 5, tzinfo=KST).astimezone(timezone.utc)
    assert review.previous_kst_day(now) == date(2026, 9, 4)


def test_invalidation_basis_census_counts_mark_fallback_firings(populated: Path) -> None:
    """검수 보류분(2026-09-06): STRUCTURAL_INVALIDATION 발화 사실의 판정 기저 — closed_confirmed None
    = 닫힌봉 미가용 mark 폴백(라이브 프레임 뒤 5s mid 표본으로 민감도↑). 발화 사실 단위이고
    포지션 수가 아니다. 다른 상황(trend_alive)은 세지 않는다."""
    basis = _report(populated)["manage"]["policy_versions"]["invalidation_basis"]
    assert basis["structural_invalidation_facts"] == 3
    assert basis["by_basis"] == [
        {"code": "mark_fallback", "count": 2},
        {"code": "closed_bar_confirmed", "count": 1},
    ]
    assert basis["mark_fallback_rate"] == pytest.approx(2 / 3)
    assert "fail-safe" in basis["note"]


def test_invalidation_basis_is_empty_not_missing_when_no_invalidation_fired(tmp_path: Path) -> None:
    data_dir = tmp_path / "auto_trade_runtime"
    data_dir.mkdir()
    _make_learning(
        data_dir,
        decisions=[("2026-09-04T01:00:00+00:00", "trend_alive", "hold")],
        contexts=[("d0", "manage:resolve:v5", False, [
            {"situation": "trend_alive", "observed_at": "2026-09-04T01:00:00+00:00",
             "evidence_refs": ["frame:x"]},
        ])],
    )
    basis = _report(data_dir)["manage"]["policy_versions"]["invalidation_basis"]
    assert basis["structural_invalidation_facts"] == 0
    assert basis["by_basis"] == []
    assert basis["mark_fallback_rate"] is None  # 0/0 은 0 이 아니라 미정의


def test_watch_census_reports_lifecycle_events_noops_and_a_per_cell_funnel(populated: Path) -> None:
    """공급 깔때기(2026-09-06): 물질화 → approached → armed → intent_emitted 가 셀별로 보이고, 대기 중
    (noop) 틱과 보류(gate)는 따로 센다 — 시나리오 행은 reap 되므로 이 census 가 유일한 흔적."""
    defers = _report(populated)["market_view"]["candidate_defer_counts"]
    assert defers["events"] == [
        {"code": "leg_armed", "count": 3},
        {"code": "intent_emitted", "count": 1},
        {"code": "leg_approached", "count": 1},
    ]
    assert defers["watch_noops"] == [{"code": "waiting_for_approach", "count": 40}]
    funnel = defers["funnel_by_cell"]
    assert funnel[0]["symbol"] == "XRPUSDT" and funnel[0]["strategy_id"] == "A6_breakdown_short_swing"
    assert funnel[0]["leg_approached"] == 1 and funnel[0]["leg_armed"] == 3
    assert funnel[0]["intent_emitted"] == 1
    # gate holds are NOT folded into the funnel events (they have their own census)
    assert "allocation:zero_weight" not in funnel[0]
    assert defers["gate_holds"][0] == {"code": "allocation:zero_weight", "count": 1260}


def test_weapons_near_miss_sums_run_counters_and_ranks_the_blocking_guard(populated: Path) -> None:
    """무기별 근접-실패 census(2026-09-06): run 별 카운터 맵을 프레임 단위로 합산해 '어느 detector 의
    어느 가드가 공급을 막나'를 순위로 낸다 — 임계 수술의 근거. 카운터가 없는 무기는 0 프레임(빈 top)."""
    weapons = _report(populated)["weapons"]
    by_id = {
        item["strategy_id"]: item
        for item in weapons["active"] + weapons["passive"] + weapons["other"]
    }
    b = by_id["B_breakout_day"]["near_miss"]
    assert b["available"] is True
    # 프레임은 detector 별(두 detector 가 같은 프레임에서 각자 멈춰도 무기 프레임은 두 배가 아니다):
    # 무기 ``frames`` = 가장 많이 멈춘 detector 의 합, detector 별 합은 따로 노출
    assert b["frames_by_detector"] == {"breakout_acceptance": 40 + 5 + 10, "breakout_flow_quality": 40 + 2}
    assert b["frames"] == max(b["frames_by_detector"].values())
    assert b["uninstrumented_frames"] == 2
    assert b["top"][0] == {"detector": "breakout_acceptance", "reason": "no_accepted_break", "frames": 50}
    assert b["top"][1] == {"detector": "breakout_flow_quality", "reason": "no_accepted_break", "frames": 40}
    l4 = by_id["L4_scalp3m_mr_scalp"]["near_miss"]
    # 계측됐으나 멈춘 프레임도 완화 후보도 0 — "미계측"(available False)과 구분된다
    assert l4 == {
        "available": True, "frames": 0, "frames_by_detector": {}, "uninstrumented_frames": 0,
        "top": [],
        "relax_admits": {"available": True, "over_edge_frames": 0, "by_reason": []},
    }


def test_weapons_near_miss_is_reported_as_unmeasured_when_the_column_is_absent(tmp_path: Path) -> None:
    """신 코드 첫 기동 전 DB(컬럼 없음)에서도 무기별 처분은 그대로 나오고 census 만 미계측으로 표기."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = data_dir / "scan_dispositions.sqlite3"
    connection = _connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE scan_dispositions (seq INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT,"
            " strategy_id TEXT, side TEXT, disposition TEXT, reason TEXT, opinion_fired INTEGER,"
            " first_event_time REAL, last_event_time REAL)"
        )
        moment = _utc("2026-09-04T01:05:00+00:00").timestamp()
        connection.execute(
            "INSERT INTO scan_dispositions (symbol, strategy_id, side, disposition, reason,"
            " opinion_fired, first_event_time, last_event_time) VALUES (?,?,?,?,?,?,?,?)",
            ("BTCUSDT", "B_breakout_day", "long", "abstain", "r", 0, moment, moment),
        )
    connection.close()
    from scripts.analysis.daily_self_review import weapons_section

    section = weapons_section(
        path, _utc("2026-09-04T00:00:00+00:00"), _utc("2026-09-05T00:00:00+00:00"), states={}
    )
    (item,) = section["active"] + section["passive"] + section["other"]
    assert item["cells"] == 1
    assert item["near_miss"]["available"] is False and "컬럼" in item["near_miss"]["reason"]


def test_weapons_margin_bins_and_relax_admits_quantify_a_threshold_relaxation(populated: Path) -> None:
    """임계 마진 census(2026-09-07): '문턱을 x% 완화하면 몇 프레임이 통과하나' — 완화 판단의 유일한
    정량 근거(0-A: 직관 완화 금지). 빈은 구간이라 각 수치는 **하한**이다."""
    weapons = _report(populated)["weapons"]
    by_id = {
        item["strategy_id"]: item
        for item in weapons["active"] + weapons["passive"] + weapons["other"]
    }
    census = by_id["B_breakout_day"]["near_miss"]
    top = {(item["detector"], item["reason"]): item for item in census["top"]}
    # 다이얼이 있는 가드에만 분포가 붙는다
    assert top[("breakout_acceptance", "acceptance_quality_below_min")]["margin_bins"] == {
        "0.50-0.80": 1, "0.80-0.95": 2, "0.95-1.00": 2
    }
    assert "margin_bins" not in top[("breakout_acceptance", "no_accepted_break")]
    assert "margin_bins" not in top[("breakout_flow_quality", "uninstrumented")]

    relax = census["relax_admits"]
    assert relax["available"] is True and relax["over_edge_frames"] == 0
    assert relax["by_reason"] == [{
        "detector": "breakout_acceptance",
        "reason": "acceptance_quality_below_min",
        "margin_frames": 5,
        "relax_5pct": 2,    # 0.95-1.00
        "relax_20pct": 4,   # + 0.80-0.95
        "relax_50pct": 5,   # + 0.50-0.80
    }]


def test_weapons_relax_admits_excludes_the_over_edge_bin_and_counts_it_separately(tmp_path: Path) -> None:
    """``>1.00`` = 비율상 통과인데 가드가 발화 — 마진 계약 위반 신호다. 완화 수치에 넣으면 없는 공급을
    있다고 세는 셈이라 배제하고, 침묵하지 않도록 따로 센다."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = _make_scans(data_dir, rows=[
        ("B_breakout_day", "abstain", False, _utc("2026-09-04T01:05:00+00:00"),
         {"breakout_acceptance": {"acceptance_quality_below_min": 6}},
         {"breakout_acceptance":
          {"acceptance_quality_below_min": {"<0.50": 3, "0.95-1.00": 1, ">1.00": 2}}}),
    ])
    section = review.weapons_section(
        path, _utc("2026-09-04T00:00:00+00:00"), _utc("2026-09-05T00:00:00+00:00"), states={}
    )
    (item,) = section["active"] + section["passive"] + section["other"]
    relax = item["near_miss"]["relax_admits"]
    assert relax["over_edge_frames"] == 2
    (entry,) = relax["by_reason"]
    assert entry["margin_frames"] == 6
    assert (entry["relax_5pct"], entry["relax_20pct"], entry["relax_50pct"]) == (1, 1, 1)


def test_weapons_relax_admits_is_unmeasured_when_only_the_margin_column_is_absent(tmp_path: Path) -> None:
    """사유 census 만 있는 DB(2026-09-06 코드로 기동)는 near_miss 절을 그대로 내고 마진 절만 미계측."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = data_dir / "scan_dispositions.sqlite3"
    connection = _connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE scan_dispositions (seq INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT,"
            " strategy_id TEXT, side TEXT, disposition TEXT, reason TEXT, opinion_fired INTEGER,"
            " first_event_time REAL, last_event_time REAL, near_miss_json TEXT)"
        )
        moment = _utc("2026-09-04T01:05:00+00:00").timestamp()
        connection.execute(
            "INSERT INTO scan_dispositions (symbol, strategy_id, side, disposition, reason,"
            " opinion_fired, first_event_time, last_event_time, near_miss_json)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            ("BTCUSDT", "B_breakout_day", "long", "abstain", "r", 0, moment, moment,
             json.dumps({"breakout_acceptance": {"acceptance_quality_below_min": 5}})),
        )
    connection.close()
    section = review.weapons_section(
        path, _utc("2026-09-04T00:00:00+00:00"), _utc("2026-09-05T00:00:00+00:00"), states={}
    )
    (item,) = section["active"] + section["passive"] + section["other"]
    census = item["near_miss"]
    assert census["available"] is True and census["frames"] == 5
    assert "margin_bins" not in census["top"][0]
    assert census["relax_admits"]["available"] is False
    assert "컬럼" in census["relax_admits"]["reason"]


def test_weapons_skips_one_corrupt_diagnostic_json_without_losing_funnel_counts(
    tmp_path: Path,
) -> None:
    """손상 near-miss JSON 한 행은 그 상세만 결측이고 03 발화·기권 집계를 죽이지 않는다."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = _make_scans(data_dir, rows=[
        ("B_breakout_day", "abstain", True, _utc("2026-09-04T01:05:00+00:00")),
    ])
    connection = _connect(path)
    with connection:
        connection.execute("UPDATE scan_dispositions SET near_miss_json = '{broken'")
    connection.close()

    section = review.weapons_section(
        path, _utc("2026-09-04T00:00:00+00:00"), _utc("2026-09-05T00:00:00+00:00"),
        states={},
    )
    assert section["available"] is True
    assert section["opinion_firings"] == 1
    assert section["abstain_top"] == [{"reason": "r", "label": "r", "count": 1}]
    assert section["unparsable_diagnostic_fields"] == 1
    (item,) = section["active"] + section["passive"] + section["other"]
    assert item["near_miss"]["missing_n"] == 1
    assert "손상" in item["near_miss"]["reason"]


def test_structured_funnel_measurement_requires_an_explicit_display() -> None:
    """dict/list repr가 운영 UI에 그대로 새지 않도록 구조값은 표시 포맷을 강제한다."""
    with pytest.raises(ValueError, match="display"):
        review._axis_measurement({"approved": 1}, available=True, valid_n=1)
