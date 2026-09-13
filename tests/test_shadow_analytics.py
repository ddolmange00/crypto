"""U7 — 섀도우 매매 분석 read model 의 순수 함수 계약.

가장 중요한 불변식은 **분할 불변**이다(A1 검수 S0 #1): 이긴 캠페인을 100 조각으로 쪼개도
기대값·PF·승률이 변하면 안 된다. 체결 행을 표본으로 세는 순간 같은 결과가 분할 수만큼
재가중되어, 지는 전략이 이기는 것처럼 보인다.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _extra in (ROOT, ROOT / "00_auto_trade" / "src"):
    if str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

from dashboard import shadow_analytics as sa

UTC = timezone.utc
BASE = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)


def _fill(action, net_pnl, *, risk=None, fee=0.0, funding=0.0, qty=1.0, price=100.0,
          slippage=None, close_reason=None, at=BASE):
    return {
        "action": action,
        "net_pnl": net_pnl,
        "fee_quote": fee,
        "allocated_funding_quote": funding,
        "initial_risk_cash": risk,
        "quantity": qty,
        "price": price,
        "slippage_bps": slippage,
        "close_reason": close_reason,
        "observed_at": at.isoformat(),
    }


def _payload(**over):
    payload = {
        "symbol": "BTCUSDT",
        "cell_side": "long",
        "cell_strategy_id": "B_breakout_day",
        "cell_regime": "trend",
        "cell_style": "day",
        "opened_at": BASE.isoformat(),
        "closed_at": (BASE + timedelta(hours=1)).isoformat(),
        "holding_seconds": 3600.0,
        "realized_net_r": 1.0,
        "cost_r": 0.2,
        "verdict": "good",
    }
    payload.update(over)
    return payload


def _episode(position_id, *, net_cash, fills=None, closed=None, **over):
    """에피소드 1건 — ``fills`` 를 주지 않으면 청산 1건으로 묶는다."""
    rows = fills if fills is not None else [
        _fill("protect", net_cash, risk=50.0, close_reason="protective_stop")
    ]
    payload = _payload(closed_at=(closed or BASE + timedelta(hours=1)).isoformat(), **over)
    return sa.build_episode(payload, position_id=position_id, fills=rows, family="f1")


# ── 분할 불변 (A1 S0 #1) ─────────────────────────────────────────────────────────────


def test_splitting_a_winning_campaign_into_100_fills_changes_nothing():
    """같은 경제적 결과를 1 체결로도, 100 체결로도 기록했을 때 지표가 같아야 한다."""
    whole = _episode("p1", net_cash=100.0)
    pieces = [
        _fill("protect", 1.0, risk=0.5, fee=0.01, close_reason="protective_stop")
        for _ in range(100)
    ]
    split = sa.build_episode(_payload(), position_id="p1", fills=pieces, family="f1")

    assert whole["net_cash"] == pytest.approx(100.0)
    assert split["net_cash"] == pytest.approx(100.0)
    assert whole["risk_cash"] == pytest.approx(50.0)
    assert split["risk_cash"] == pytest.approx(50.0)

    one = sa.episode_metrics([whole])
    many = sa.episode_metrics([split])
    for key in ("episodes", "expectancy_cash", "avg_net_r", "win_rate", "net_cash_total"):
        assert one[key] == pytest.approx(many[key]), key


def test_the_review_counterexample_minus_one_minus_one_plus_one_holds_at_episode_grain():
    """A1 반례: 결과 −1,−1,+1 에서 승리 캠페인만 100 분할해도 평균이 뒤집히지 않는다.

    체결 행을 표본으로 세면 평균이 −0.333 → +0.961 로 바뀐다(검수가 실행한 산술 반례).
    """
    losers = [
        _episode("loss-1", net_cash=-50.0, closed=BASE + timedelta(hours=1)),
        _episode("loss-2", net_cash=-50.0, closed=BASE + timedelta(hours=2)),
    ]
    winner_pieces = [
        _fill("protect", 0.5, risk=0.5, close_reason="protective_stop") for _ in range(100)
    ]
    winner = sa.build_episode(
        _payload(closed_at=(BASE + timedelta(hours=3)).isoformat()),
        position_id="win-1",
        fills=winner_pieces,
        family="f1",
    )
    metrics = sa.episode_metrics([*losers, winner])
    assert metrics["episodes"] == 3, "표본 단위는 에피소드다 — 체결 102 건이 아니다"
    assert metrics["expectancy_cash"] == pytest.approx(-50.0 / 3)
    assert metrics["win_rate"] == pytest.approx(1 / 3)
    assert metrics["profit_factor"] == pytest.approx(50.0 / 100.0)


def test_slippage_is_notional_weighted_so_splitting_does_not_move_it():
    """단순 평균이면 작은 조각이 큰 조각과 같은 무게를 가져 분할이 숫자를 움직인다."""
    whole = sa.build_episode(
        _payload(),
        position_id="p1",
        fills=[_fill("protect", 10.0, risk=5.0, qty=10.0, price=100.0, slippage=2.0,
                     close_reason="protective_stop")],
        family="f1",
    )
    split = sa.build_episode(
        _payload(),
        position_id="p1",
        fills=[
            _fill("protect", 9.0, risk=4.5, qty=9.0, price=100.0, slippage=2.0,
                  close_reason="protective_stop"),
            _fill("protect", 1.0, risk=0.5, qty=1.0, price=100.0, slippage=2.0,
                  close_reason="protective_stop"),
        ],
        family="f1",
    )
    assert whole["slippage_bps"] == pytest.approx(2.0)
    assert split["slippage_bps"] == pytest.approx(2.0)


def test_risk_denominator_sums_exit_fills_only():
    """R 분모 = 청산 체결의 initial_risk_cash 합(원장 ``realized_net_r`` 과 같은 분모)."""
    episode = sa.build_episode(
        _payload(),
        position_id="p1",
        fills=[
            _fill("entry", 0.0, risk=999.0),
            _fill("add", 0.0, risk=888.0),
            _fill("reduce", 5.0, risk=20.0, close_reason="manage:signal_decay"),
            _fill("protect", 5.0, risk=30.0, close_reason="protective_stop"),
        ],
        family="f1",
    )
    assert episode["risk_cash"] == pytest.approx(50.0)


# ── 그룹 대사 불변식 ─────────────────────────────────────────────────────────────────


def test_group_totals_reconcile_to_the_overall_totals_on_every_axis():
    """모든 에피소드가 정확히 한 그룹에 들어간다 — 라벨이 없어도 버려지지 않는다."""
    episodes = [
        _episode("a", net_cash=10.0, cell_strategy_id="B_breakout_day"),
        _episode("b", net_cash=-20.0, cell_strategy_id="L1_fvg_reclaim_day"),
        _episode("c", net_cash=30.0, cell_strategy_id=None, cell_regime=None),
    ]
    overall = sa.episode_metrics(episodes)
    for axis in sa.GROUPING_KEYS:
        groups = sa.group_analytics(episodes, axis)
        assert sum(row["episodes"] for row in groups) == overall["episodes"], axis
        assert sum(row["net_cash_total"] for row in groups) == pytest.approx(
            overall["net_cash_total"]
        ), axis


def test_unlabelled_values_go_to_a_bucket_instead_of_being_dropped():
    episodes = [_episode("c", net_cash=30.0, cell_regime=None)]
    groups = sa.group_analytics(episodes, "regime")
    assert [row["value"] for row in groups] == [sa.UNLABELLED]


def test_unknown_grouping_key_is_refused():
    with pytest.raises(ValueError):
        sa.group_analytics([], "no_such_axis")


# ── MAE/MFE basis 분리 ───────────────────────────────────────────────────────────────


def test_the_two_bases_never_borrow_each_others_numbers():
    """basis 라벨이 선언된 쪽에만 값이 귀속된다 — 한 칸에 섞이면 근거가 사라진다."""
    episode = _episode(
        "p1",
        net_cash=10.0,
        excursion_basis=sa.DECISION_SAMPLED_BASIS,
        excursion_coverage="sampled_only",
        excursion_sample_count=42,
        mae_r=0.4,
        peak_favorable_r=1.6,
    )
    metrics = sa.episode_metrics([episode])
    decision = metrics["excursion"][sa.DECISION_SAMPLED_BASIS]
    mark = metrics["excursion"][sa.MARK_PATH_BASIS]
    assert decision["n_measured"] == 1
    assert decision["mae_r"]["p50"] == pytest.approx(0.4)
    assert decision["mfe_r"]["p50"] == pytest.approx(1.6)
    assert mark["n_measured"] == 0
    assert mark["mae_r"]["p50"] is None
    assert mark["reason"], "표본 0 은 사유를 달고 나와야 한다(0 으로 위장 금지)"


def test_an_undeclared_basis_is_counted_not_silently_attributed():
    """basis 없이 mae_r 만 있는 구 스키마 행이 새 basis 통계에 몰래 섞이지 않는다."""
    episode = _episode("p1", net_cash=10.0, mae_r=0.9, peak_favorable_r=2.0)
    metrics = sa.episode_metrics([episode])
    assert metrics["excursion"][sa.DECISION_SAMPLED_BASIS]["n_measured"] == 0
    assert metrics["excursion"]["basis_undeclared"] == 1


# ── 포획률 = 기존 현금경로 계약 ──────────────────────────────────────────────────────


def test_only_cash_capture_v2_ratios_are_aggregated():
    versioned = _episode(
        "v2", net_cash=10.0, capture_metric_version="cash_capture.v2", capture_ratio=0.8
    )
    legacy = _episode("v1", net_cash=10.0, capture_metric_version="cash_capture.v1",
                      capture_ratio=0.2)
    unversioned = _episode("none", net_cash=10.0, capture_ratio=0.1)
    metrics = sa.episode_metrics([versioned, legacy, unversioned])
    assert metrics["n_with_capture"] == 1
    assert metrics["capture_ratio_median"] == pytest.approx(0.8)
    assert legacy["capture"]["ratio"] is None
    assert legacy["capture"]["legacy_ratio"] == pytest.approx(0.2)


def test_capture_absence_reports_a_reason_rather_than_a_zero():
    episode = _episode("v2", net_cash=10.0, capture_metric_version="cash_capture.v2",
                       capture_ratio=None)
    metrics = sa.episode_metrics([episode])
    assert metrics["capture_ratio_median"] is None
    assert metrics["n_with_capture"] == 0
    assert "표본 0" in metrics["capture_reason"]


def test_profit_factor_is_undefined_rather_than_infinite_without_losses():
    metrics = sa.episode_metrics([_episode("w", net_cash=5.0)])
    assert metrics["profit_factor"] is None
    assert metrics["profit_factor_reason"]


# ── 드리프트 ─────────────────────────────────────────────────────────────────────────


def _series(values, *, reason="protective_stop"):
    return [
        _episode(
            f"p{index}",
            net_cash=value,
            closed=BASE + timedelta(hours=index),
            fills=[_fill("protect", value, risk=50.0, close_reason=reason)],
        )
        for index, value in enumerate(values)
    ]


def test_drift_reports_insufficient_sample_below_the_minimum():
    verdicts = sa.detect_drift(_series([1.0] * 10))
    assert {v["verdict"] for v in verdicts} == {"insufficient_sample"}
    assert all(v["reason"] for v in verdicts)
    assert all(v["evidence_ids"] == [] for v in verdicts)


def test_a_sustained_collapse_in_expectancy_is_flagged_as_drift():
    """baseline 60 건이 +10 근처, 최근 두 창 40 건이 −40 → 2 창 연속 2σ 이탈."""
    baseline = [10.0 + (index % 5) for index in range(60)]
    recent = [-40.0 - (index % 5) for index in range(40)]
    verdicts = {v["metric"]: v for v in sa.detect_drift(_series(baseline + recent))}
    expectancy = verdicts["expectancy_cash"]
    assert expectancy["verdict"] == "drift"
    assert expectancy["direction"] == "악화"
    assert expectancy["z"] < -sa.DRIFT_SIGMA
    assert len(expectancy["z_series"]) == sa.DRIFT_CONSECUTIVE_WINDOWS
    assert expectancy["evidence_ids"], "드리프트는 근거 에피소드를 들고 나와야 한다"


def test_a_stable_series_is_not_flagged():
    verdicts = {v["metric"]: v for v in sa.detect_drift(_series([10.0 + (i % 7) for i in range(100)]))}
    assert verdicts["expectancy_cash"]["verdict"] == "stable"


def _fee_series(fees, *, offset=0):
    return [
        _episode(
            f"f{offset + index}", net_cash=1.0, closed=BASE + timedelta(hours=offset + index),
            fills=[_fill("protect", 1.0, risk=100.0, fee=fee, close_reason="protective_stop")],
        )
        for index, fee in enumerate(fees)
    ]


def test_rising_cost_is_reported_as_deterioration_not_improvement():
    """극성을 곱하지 않으면 수수료가 오른 것을 '개선'이라 부르게 된다."""
    baseline = _fee_series([1.0 + (index % 5) * 0.1 for index in range(60)])
    recent = _fee_series([40.0 + (index % 5) * 0.1 for index in range(40)], offset=100)
    verdicts = {v["metric"]: v for v in sa.detect_drift(baseline + recent)}
    fee = verdicts["fee_share"]
    assert fee["verdict"] == "drift"
    assert fee["z"] > 0, "수수료 비중이 올랐다"
    assert fee["direction"] == "악화"
    assert fee["polarity"] == -1


def test_a_zero_variance_baseline_refuses_to_judge_instead_of_dividing_by_zero():
    """baseline 이 상수면 σ=0 이라 z 가 정의되지 않는다 — 무한대를 만들지 않고 보류한다."""
    baseline = _fee_series([1.0] * 60)
    recent = _fee_series([40.0] * 40, offset=100)
    verdicts = {v["metric"]: v for v in sa.detect_drift(baseline + recent)}
    fee = verdicts["fee_share"]
    assert fee["verdict"] == "sigma_undefined"
    assert fee["z"] is None
    assert fee["reason"]


def test_drift_is_deterministic_across_runs():
    episodes = _series([10.0 + (index % 9) for index in range(120)])
    assert sa.detect_drift(episodes) == sa.detect_drift(episodes)


def test_invalidation_rate_counts_only_invalidation_close_reasons():
    episodes = (
        _series([1.0] * 3, reason="manage:structural_invalidation")
        + [_episode("x", net_cash=1.0, closed=BASE + timedelta(hours=9))]
    )
    assert sa.episode_metrics(episodes)["invalidation_rate"] == pytest.approx(0.75)


# ── registry ─────────────────────────────────────────────────────────────────────────


def test_registry_maps_trials_and_keeps_missing_promotion_fields_null_with_a_reason():
    registry = sa.registry_view(
        trials=[
            {"trial_id": "t2", "campaign_id": "c1", "hypothesis": "h2",
             "created_at": "2026-09-02", "mode": "research_replay"},
            {"trial_id": "t1", "campaign_id": "c0", "hypothesis": "h1",
             "created_at": "2026-09-01", "mode": "research_replay"},
        ],
        holdouts=[{"campaign_id": "c1", "holdout_id": "h", "requested_at": "2026-09-03"}],
        graduation_proposals=[{"eligible": True, "already_applied": False}],
    )
    assert [row["trial_id"] for row in registry["trials"]] == ["t1", "t2"], "생성 순 정렬"
    assert registry["trials"][1]["holdout_used"] is True
    assert registry["trials"][0]["holdout_used"] is False
    assert registry["trial_count"] == 2
    assert registry["holdout_used_count"] == 1
    assert registry["graduation_pending"] == 1
    for row in registry["trials"]:
        assert row["promoted_at"] is None and row["promoted_at_reason"]
        assert row["rollback_ref"] is None and row["rollback_ref_reason"]


def test_registry_reuses_the_existing_approval_route_and_adds_no_mutation():
    registry = sa.registry_view()
    assert registry["approval_route"] == "/api/graduation_apply"
    assert registry["graduation_route"] == "/api/graduation"


def test_the_forbidden_auto_change_table_is_fixed_and_excludes_the_allowed_budget_items():
    registry = sa.registry_view()
    forbidden = {row["item"] for row in registry["auto_change_forbidden"]}
    allowed = {row["item"] for row in registry["auto_change_allowed_with_budget"]}
    assert "체결·비용 모형" in forbidden
    assert "PIT·coverage 정의" in forbidden
    assert "라벨·지평·R 분모" in forbidden
    assert "holdout·trial 기록" in forbidden
    assert "kill·리스크 경계" in forbidden
    assert not forbidden & allowed, "같은 항목이 금지·허용 양쪽에 있으면 계약이 아니다"
    assert all(row["state"] == "승격 전까지 제안" for row in registry["auto_change_allowed_with_budget"])


def test_a_missing_trial_ledger_is_reported_as_unavailable_with_a_reason():
    registry = sa.registry_view(reason="trial 원장 없음")
    assert registry["available"] is False
    assert registry["reason"] == "trial 원장 없음"


# ── 보드 ─────────────────────────────────────────────────────────────────────────────


def test_board_orders_by_priority_then_category_then_title_deterministically():
    board = sa.build_board(
        drift=[{"metric": "expectancy_cash", "verdict": "drift", "direction": "악화",
                "baseline": 1, "recent": -1, "z": -3, "sigma": 1, "recent_episodes": 20}],
        coverage={"gaps": [
            {"title": "원장 읽기 실패 — x", "evidence": "e", "severity": "차단"},
            {"title": "정보성 결측", "evidence": "e", "severity": "정보"},
        ]},
        registry={"graduation_pending": 2, "trials": []},
        plan_items=[{"code": "U9", "title": "미완 항목", "done": False, "marker": "미표기"},
                    {"code": "U0", "title": "끝난 항목", "done": True, "marker": "완료 표기"}],
    )
    assert [item["severity"] for item in board] == ["차단", "주의", "정보", "정보", "정보"]
    assert board[0]["title"] == "원장 읽기 실패 — x"
    assert board == sa.build_board(
        drift=[{"metric": "expectancy_cash", "verdict": "drift", "direction": "악화",
                "baseline": 1, "recent": -1, "z": -3, "sigma": 1, "recent_episodes": 20}],
        coverage={"gaps": [
            {"title": "원장 읽기 실패 — x", "evidence": "e", "severity": "차단"},
            {"title": "정보성 결측", "evidence": "e", "severity": "정보"},
        ]},
        registry={"graduation_pending": 2, "trials": []},
        plan_items=[{"code": "U9", "title": "미완 항목", "done": False, "marker": "미표기"},
                    {"code": "U0", "title": "끝난 항목", "done": True, "marker": "완료 표기"}],
    )
    assert "U0" not in " ".join(item["title"] for item in board), "완료 표기 행은 할 일이 아니다"
    assert any(item["owner"] == "대표님 승인" for item in board)


def test_stable_drift_never_becomes_a_board_item():
    board = sa.build_board(
        drift=[{"metric": "win_rate", "verdict": "stable", "direction": "개선"}],
        coverage={"gaps": []},
        registry={"graduation_pending": 0, "trials": []},
    )
    assert board == []


def test_an_exhausted_holdout_without_a_promotion_receipt_becomes_a_board_item():
    board = sa.build_board(
        drift=[],
        coverage={"gaps": []},
        registry={"graduation_pending": 0, "trials": [
            {"trial_id": "t1", "holdout_used": True, "promoted_at": None,
             "holdout_id": "h1", "holdout_requested_at": "2026-09-03"},
        ]},
    )
    assert len(board) == 1
    assert "홀드아웃 소진" in board[0]["title"]


# ── PLAN 파싱 ────────────────────────────────────────────────────────────────────────


PLAN_FIXTURE = """
<a id="other"></a>
| U9 | 다른 절의 행 | x | y | z |

<a id="upgrade-campaign-20260913"></a>
## 캠페인

| # | 슬라이스 | 완료 결과 | 소유 파일 | 검증 |
|---|---|---|---|---|
| U0 | 트리 green ✅ | a | b | c |
| U7 | 자가발전 페이지 | a | b | c |

<a id="next"></a>
| U8 | 이 절 밖의 행 | a | b | c |
"""


def test_plan_items_are_read_from_the_campaign_section_only():
    items = sa.parse_plan_items(PLAN_FIXTURE)
    assert [item["code"] for item in items] == ["U0", "U7"]
    assert items[0]["done"] is True and items[0]["marker"] == "완료 표기"
    assert items[1]["done"] is False and items[1]["marker"] == "미표기"


def test_a_missing_anchor_yields_no_plan_items_rather_than_guessing():
    assert sa.parse_plan_items(PLAN_FIXTURE, anchor="no-such-anchor") == []


# ── 창·PIT ───────────────────────────────────────────────────────────────────────────


def test_windows_slice_by_closed_at_and_open_episodes_stay_separate():
    cutoff = BASE + timedelta(days=40)
    episodes = [
        _episode("old", net_cash=1.0, closed=cutoff - timedelta(days=35)),
        _episode("mid", net_cash=2.0, closed=cutoff - timedelta(days=20)),
        _episode("new", net_cash=3.0, closed=cutoff - timedelta(days=2)),
    ]
    view = sa.analytics_view(
        episodes, cutoff=cutoff, open_episodes=[{"position_id": "live", "fill_count": 2}]
    )
    assert view["windows"]["7d"]["overall"]["episodes"] == 1
    assert view["windows"]["30d"]["overall"]["episodes"] == 2
    assert view["windows"]["all"]["overall"]["episodes"] == 3
    assert view["open_episodes"]["count"] == 1
    assert view["windows"]["all"]["overall"]["net_cash_total"] == pytest.approx(6.0)


def test_daily_rollup_uses_the_kst_calendar_day():
    """UTC 16:00 은 KST 로 다음 날이다 — 롤업 경계가 KST 임을 잠근다."""
    episode = _episode(
        "p1", net_cash=1.0, closed=datetime(2026, 9, 10, 16, 30, tzinfo=UTC)
    )
    view = sa.analytics_view([episode], cutoff=datetime(2026, 9, 12, tzinfo=UTC))
    assert [row["kst_day"] for row in view["daily"]] == ["2026-09-11"]


def test_session_bucket_labels_are_six_hour_utc_windows():
    assert sa.session_bucket(datetime(2026, 9, 1, 0, 0, tzinfo=UTC)) == "UTC 00-06"
    assert sa.session_bucket(datetime(2026, 9, 1, 13, 5, tzinfo=UTC)) == "UTC 12-18"
    assert sa.session_bucket(None) == sa.UNLABELLED


def test_a_naive_cutoff_is_refused():
    """tz 없는 시각은 KST/UTC 를 추정하게 만든다 — 받지 않는다."""
    with pytest.raises(ValueError):
        sa.self_improvement_read_model(
            learning_db=Path("x"), runtime_db=Path("x"), risk_db=Path("x"),
            as_of=datetime(2026, 9, 1),  # noqa: DTZ001 — naive 입력이 거부되는지가 검증 대상
        )


# ── 원장 부재 = 사유 (조용한 빈 화면 금지) ───────────────────────────────────────────


def test_a_real_trial_ledger_is_read_into_the_registry(tmp_path):
    """trial 원장이 실제로 있으면 registry 가 그 행을 읽는다(오프라인 CLI 가 쓰는 스키마)."""
    import sqlite3

    from auto_trade.learn.trials import SqliteTrialLedger

    trials_db = tmp_path / "trials.sqlite3"
    SqliteTrialLedger(trials_db)  # 스키마 SSOT — 여기서 DDL 을 복제하지 않는다
    with sqlite3.connect(trials_db) as connection:
        connection.execute(
            "INSERT INTO trial_records (trial_id, campaign_id, hypothesis, code_digest, "
            "data_digest, config_digest, created_at, mode) VALUES (?,?,?,?,?,?,?,?)",
            ("t1", "c1", "더 좁은 스톱이 낫다", "cd", "dd", "fd", "2026-09-01", "research_replay"),
        )
        connection.execute(
            "INSERT INTO holdout_access (campaign_id, holdout_id, requested_at, reason, "
            "data_identity, trial_id) VALUES (?,?,?,?,?,?)",
            ("c1", "h1", "2026-09-05", "final", "id", "t1"),
        )
    payload = sa.self_improvement_read_model(
        learning_db=tmp_path / "learning.sqlite3",
        runtime_db=tmp_path / "runtime.sqlite3",
        risk_db=tmp_path / "risk_decisions.sqlite3",
        trials_db=trials_db,
        as_of=datetime(2026, 9, 13, tzinfo=UTC),
    )
    registry = payload["registry"]
    assert registry["available"] is True and registry["reason"] is None
    assert registry["trial_count"] == 1
    row = registry["trials"][0]
    assert row["trial_id"] == "t1"
    assert row["hypothesis"] == "더 좁은 스톱이 낫다"
    assert row["holdout_used"] is True and row["holdout_id"] == "h1"
    assert row["promoted_at"] is None and row["promoted_at_reason"]
    assert any("홀드아웃 소진" in item["title"] for item in payload["board"])


def test_missing_ledgers_surface_as_blocking_board_items(tmp_path):
    payload = sa.self_improvement_read_model(
        learning_db=tmp_path / "learning.sqlite3",
        runtime_db=tmp_path / "runtime.sqlite3",
        risk_db=tmp_path / "risk_decisions.sqlite3",
        as_of=datetime(2026, 9, 13, tzinfo=UTC),
    )
    assert payload["available"] is True
    assert payload["errors"], "원장 부재는 사유로 드러나야 한다"
    blocking = [item for item in payload["board"] if item["severity"] == "차단"]
    assert blocking, "읽기 실패가 보드에 차단 항목으로 올라와야 한다"
    assert all("없음" in item["evidence"] for item in blocking)
    assert payload["registry"]["available"] is False
    assert payload["drift_thresholds"]["status"] == "unverified initial"
