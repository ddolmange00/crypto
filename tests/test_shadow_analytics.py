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

    from auto_trade.research.learn.trials import SqliteTrialLedger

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


# ── 청산 경제값 결측 (A2 검수 S1 #13) ────────────────────────────────────────────────


def test_an_exit_with_unknown_economics_is_not_counted_as_a_measured_break_even():
    """검수 반례: ``protect`` 1건의 ``net_pnl=None`` 이 현금 0 · 측정 1 · 본전 1 로 집계됐다."""
    episode = sa.build_episode(
        _payload(),
        position_id="p-unknown",
        fills=[_fill("protect", None, risk=50.0, close_reason="protective_stop")],
        family="f1",
    )
    assert episode["net_cash"] is None, "모르는 청산은 0 이 아니다"
    assert episode["missing_economics"] == 1
    assert episode["missing_economics_reason"]

    metrics = sa.episode_metrics([episode])
    assert metrics["episodes"] == 1
    assert metrics["net_cash_measured"] == 0, "측정된 표본이 아니다"
    assert metrics["flat"] == 0 and metrics["wins"] == 0 and metrics["losses"] == 0
    assert metrics["net_cash_total"] is None and metrics["win_rate"] is None
    assert metrics["missing_economics_episodes"] == 1
    assert metrics["missing_economics_fills"] == 1
    assert metrics["missing_economics_reason"]


def test_a_closed_episode_with_no_visible_exit_fill_is_unknown_not_break_even():
    """#13 의 형제: 청산 체결이 하나도 안 보이면 실현 현금은 0 이 아니라 **미상**이다."""
    episode = sa.build_episode(
        _payload(),
        position_id="entry-only",
        fills=[_fill("entry", None, qty=1.0, price=100.0, risk=10.0)],
        family="f1",
    )
    assert episode["net_cash"] is None
    assert "청산 체결이 보이지 않음" in episode["missing_economics_reason"]
    metrics = sa.episode_metrics([episode])
    assert metrics["net_cash_measured"] == 0 and metrics["flat"] == 0
    assert metrics["missing_economics_episodes"] == 1

def test_an_entry_fill_without_net_pnl_is_unrealised_not_missing():
    """진입 체결의 NULL 은 정상값(아직 실현 없음) — 결측으로 세면 열린 표본이 전부 사라진다."""
    episode = sa.build_episode(
        _payload(),
        position_id="p-open-leg",
        fills=[
            _fill("entry", None, qty=1.0, price=100.0),
            _fill("protect", 12.0, risk=10.0, close_reason="protective_stop"),
        ],
        family="f1",
    )
    assert episode["missing_economics"] == 0
    assert episode["net_cash"] == pytest.approx(12.0)


# ── 펀딩 부호 (A2 검수 S1 #15) ───────────────────────────────────────────────────────


def _funding_series(values, *, offset=0):
    return [
        _episode(
            f"fund{offset + index}",
            net_cash=1.0,
            closed=BASE + timedelta(hours=offset + index),
            fills=[
                _fill("protect", 1.0, risk=100.0, funding=value, close_reason="protective_stop")
            ],
        )
        for index, value in enumerate(values)
    ]


def test_received_funding_is_an_improvement_not_a_rising_cost():
    """검수 반례: 지급 −10…−14 → 수취 +40…+44 가 비용비중 .12 → .42 '악화' 로 나왔다.

    원장 항등식은 ``net_pnl = realized_pnl − fee − allocated_entry_fee + funding`` 이므로 펀딩
    **양수 = 수취**다. ``abs()`` 를 씌우면 받은 돈이 늘어난 것을 비용 상승으로 보고하게 된다.
    """
    baseline = _funding_series([-10.0 - (index % 5) for index in range(60)])
    recent = _funding_series([40.0 + (index % 5) for index in range(40)], offset=100)
    verdicts = {v["metric"]: v for v in sa.detect_drift(baseline + recent)}
    funding = verdicts["funding_cost_share"]

    assert funding["baseline"] > 0, "지급 구간은 순비용(양수)이다"
    assert funding["recent"] < 0, "수취 구간은 순이익(음수)이다"
    assert funding["verdict"] == "drift"
    assert funding["direction"] == "개선", "받은 펀딩이 늘어난 것은 악화가 아니다"
    assert funding["polarity"] == -1


def test_a_fee_rebate_is_an_improvement_not_a_cost():
    """수수료도 같은 계열 — 원장이 '리베이트는 음수이며 잘라내지 말 것'이라 명시한다."""
    paid = _fee_series([2.0 + (index % 5) * 0.1 for index in range(60)])
    rebated = _fee_series([-3.0 - (index % 5) * 0.1 for index in range(40)], offset=100)
    fee = {v["metric"]: v for v in sa.detect_drift(paid + rebated)}["fee_share"]
    assert fee["baseline"] > 0 and fee["recent"] < 0
    assert fee["verdict"] == "drift" and fee["direction"] == "개선"


def test_a_cost_share_without_approved_risk_is_undefined_rather_than_zero():
    rows = [
        sa.build_episode(
            _payload(),
            position_id="no-risk",
            fills=[_fill("protect", 1.0, risk=None, funding=-5.0, close_reason="x")],
            family="f1",
        )
    ]
    assert sa._metric_funding_share(rows) is None
    assert sa._metric_fee_share(rows) is None


# ── 지표별 유효 표본 (A2 검수 S1 #14) ────────────────────────────────────────────────


def test_the_minimum_sample_gate_counts_valid_observations_not_rows():
    """검수 반례: 20 행 중 ``net_r`` 하나만 유효해도 ``recent_episodes=20`` 으로 z 를 냈다(−4056).

    행 수 대신 **그 지표의 유효 관측 수**로 세면 같은 입력이 ``insufficient_sample`` 이 된다.
    """
    episodes = []
    for index in range(120):
        # ``net_cash`` 는 전부 유효하고 ``net_r`` 만 20 건에 1 건 꼴로 유효하다.
        payload = _payload(realized_net_r=(-40.0 if index % 20 == 0 else None))
        payload["closed_at"] = (BASE + timedelta(hours=index)).isoformat()
        episodes.append(
            sa.build_episode(
                payload,
                position_id=f"v{index}",
                fills=[_fill("protect", 1.0 + (index % 5), risk=50.0, close_reason="x")],
                family="f1",
            )
        )
    verdicts = {v["metric"]: v for v in sa.detect_drift(episodes)}

    net_r = verdicts["avg_net_r"]
    assert net_r["verdict"] == "insufficient_sample"
    assert net_r["valid_observations"] == 6 and net_r["rows"] == 120
    assert net_r["z"] is None, "유효 관측 6건으로 z 를 내면 안 된다"
    assert "유효 관측" in net_r["reason"]

    # 같은 원장에서 표본이 충분한 지표는 계속 판정한다 — 지표 하나의 결측이 표 전체를 지우지 않는다.
    assert verdicts["expectancy_cash"]["verdict"] in {"drift", "stable"}
    assert verdicts["expectancy_cash"]["valid_observations"] == 120


def test_an_unknown_exit_reason_is_not_counted_as_a_non_invalidation():
    """사유를 모르는 청산을 '무효화 아님'으로 세면 결측이 분모에만 들어가 비율이 낮아진다."""
    known = [
        _episode(f"k{index}", net_cash=1.0, closed=BASE + timedelta(hours=index))
        for index in range(10)
    ]
    unknown = [
        _episode(
            f"u{index}",
            net_cash=1.0,
            closed=BASE + timedelta(hours=100 + index),
            fills=[_fill("protect", 1.0, risk=50.0, close_reason=None)],
        )
        for index in range(200)
    ]
    verdict = {v["metric"]: v for v in sa.detect_drift(known + unknown)}["invalidation_rate"]
    assert verdict["valid_observations"] == 10
    assert verdict["verdict"] == "insufficient_sample"


def test_the_bootstrap_reports_how_many_draws_backed_its_sigma():
    sigma, draws = sa._bootstrap_sigma(
        _series([1.0 + (index % 7) for index in range(40)]),
        sa._metric_expectancy,
        size=20,
        resamples=50,
        seed=1,
    )
    assert sigma is not None and draws == 50


# ── 원장 조회 fixture (load_episodes DB 계약) ────────────────────────────────────────

_FILL_INSERT = """
INSERT INTO shadow_account_fills (
    event_id, client_order_id, position_id, action, side, quantity, price,
    realized_pnl, fee_quote, initial_risk_cash, allocated_entry_fee_quote,
    net_pnl, net_r, observed_at, available_at, allocated_funding_quote,
    close_reason, slippage_bps, economics_digest, funding_complete,
    base_allocated_funding_quote, base_net_pnl, base_net_r,
    base_economics_digest, base_funding_complete, visible_at
) VALUES (
    :event_id, :client_order_id, :position_id, :action, :side, :quantity, :price,
    :realized_pnl, :fee_quote, :initial_risk_cash, :allocated_entry_fee_quote,
    :net_pnl, :net_r, :observed_at, :available_at, :allocated_funding_quote,
    :close_reason, :slippage_bps, :digest, :funding_complete,
    :allocated_funding_quote, :net_pnl, :net_r, :digest, :funding_complete, :visible_at
)
"""


def _fill_values(
    event_id,
    position_id,
    action,
    *,
    quantity=1.0,
    price=100.0,
    realized_pnl=0.0,
    fee=0.0,
    risk=0.0,
    allocated_entry_fee=0.0,
    net_pnl=None,
    funding=0.0,
    close_reason=None,
    observed_at=BASE,
    available_at=None,
    visible_at=None,
):
    available = available_at or observed_at
    return {
        "event_id": event_id,
        "client_order_id": f"co-{event_id}",
        "position_id": position_id,
        "action": action,
        "side": "long",
        "quantity": quantity,
        "price": price,
        "realized_pnl": realized_pnl,
        "fee_quote": fee,
        "initial_risk_cash": risk,
        "allocated_entry_fee_quote": allocated_entry_fee,
        "net_pnl": net_pnl,
        "net_r": None if net_pnl is None or not risk else net_pnl / risk,
        "observed_at": observed_at.isoformat(),
        "available_at": available.isoformat(),
        "allocated_funding_quote": funding,
        "close_reason": close_reason,
        "slippage_bps": None,
        "digest": f"digest-{event_id}",
        "funding_complete": 1,
        "visible_at": (visible_at or available).timestamp(),
    }


def _runtime_db(tmp_path, fills, *, campaign_tables=True):
    """실 effect store 스키마 위의 체결 원장 — 컬럼 계약을 테스트가 지어내지 않는다."""
    import sqlite3 as _sqlite3

    from auto_trade.storage.effect_store import SqliteEffectStore

    path = tmp_path / "runtime.sqlite3"
    store = SqliteEffectStore(path)
    store.close()
    with _sqlite3.connect(path) as connection:
        for values in fills:
            connection.execute(_FILL_INSERT, values)
        if not campaign_tables:
            connection.execute("DROP TABLE IF EXISTS trade_campaigns_v1")
    return path


def _record_campaign(
    runtime_db, campaign_id, parents, fills_by_parent, *, at=BASE, cash=None, symbol="BTCUSDT"
):
    """캠페인 관계 1건 기록 — 실 스키마(``install_campaign_schema``)에 그대로 넣는다."""
    import sqlite3 as _sqlite3

    stamp = at.timestamp()
    with _sqlite3.connect(runtime_db) as connection:
        connection.execute(
            "INSERT INTO trade_campaigns_v1 (trade_campaign_id, thesis_root_id, scenario_id, "
            "symbol, opened_at, initial_risk_budget_cash, budget_policy_version, "
            "source_state_digest, written_at, visible_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (campaign_id, f"root-{campaign_id}", f"scn-{campaign_id}", symbol, stamp,
             1000.0, "v1", None, stamp, stamp),
        )
        for parent in parents:
            layer_id = f"{campaign_id}:{parent}"
            connection.execute(
                "INSERT INTO inventory_layers_v1 (layer_id, trade_campaign_id, planned_leg_id, "
                "parent_position_id, entry_role, evidence_digest, written_at, visible_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (layer_id, campaign_id, f"leg-{parent}", parent, "entry",
                 f"ev-{parent}", stamp, stamp),
            )
            for values in fills_by_parent[parent]:
                connection.execute(
                    "INSERT INTO layer_fill_attributions_v1 (event_id, layer_id, "
                    "parent_position_id, signed_quantity, share, source_economics_digest, "
                    "written_at, visible_at) VALUES (?,?,?,?,?,?,?,?)",
                    (values["event_id"], layer_id, parent,
                     values["quantity"] if values["action"] in ("entry", "add")
                     else -values["quantity"],
                     1.0, values["digest"], stamp, stamp),
                )
        if cash is not None:
            connection.execute(
                "INSERT INTO campaign_cash_events_v1 (event_key, trade_campaign_id, "
                "parent_position_id, realized_pnl_cash, paid_fee_cash, signed_funding_cash, "
                "cumulative_net_cash, loss_high_water_cash, source_digest, available_at, "
                "written_at, visible_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"cash-{campaign_id}", campaign_id, parents[0], cash, 0.0, 0.0, cash,
                 0.0, f"cd-{campaign_id}", stamp, stamp, stamp),
            )


def _learning_db(tmp_path, rows):
    """``exit_reviews`` 실 스키마(``SqliteExitReviewStore._initialize``)와 같은 컬럼 순서."""
    import json
    import sqlite3 as _sqlite3

    path = tmp_path / "learning.sqlite3"
    with _sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS exit_reviews ("
            "position_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, closed_at TEXT NOT NULL, "
            "reviewed_at TEXT NOT NULL, verdict TEXT NOT NULL, regret_kind TEXT NOT NULL, "
            "realized_net_r REAL, markout_final_r REAL, payload_json TEXT NOT NULL, "
            "visible_at TEXT)"
        )
        for position_id, payload, visible_at in rows:
            connection.execute(
                "INSERT INTO exit_reviews VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    position_id,
                    payload.get("symbol", "BTCUSDT"),
                    payload["closed_at"],
                    payload["closed_at"],
                    payload.get("verdict", "good"),
                    payload.get("regret_kind", "captured"),
                    payload.get("realized_net_r"),
                    None,
                    json.dumps(payload),
                    None if visible_at is None else visible_at.isoformat(),
                ),
            )
    return path


def _campaign_split_fixture(tmp_path, *, campaign_tables=True, with_campaign=True, cash=None):
    """검수 반례 그대로: 이긴 캠페인 1건(+100/100)을 부모 100 개로 쪼개고 진 포지션 2건(−10/10)."""
    fills: list[dict] = []
    fills_by_parent: dict[str, list[dict]] = {}
    reviews: list[tuple] = []
    winners = [f"w-{index:02d}" for index in range(100)]
    for index, parent in enumerate(winners):
        entry = _fill_values(
            f"e-{parent}", parent, "entry", risk=1.0,
            observed_at=BASE + timedelta(minutes=index),
        )
        exit_fill = _fill_values(
            f"x-{parent}", parent, "protect", price=101.0, realized_pnl=1.0, risk=1.0,
            net_pnl=1.0, close_reason="protective_stop",
            observed_at=BASE + timedelta(minutes=index, seconds=30),
        )
        fills_by_parent[parent] = [entry, exit_fill]
        fills.extend((entry, exit_fill))
        reviews.append(
            (
                parent,
                _payload(
                    closed_at=(BASE + timedelta(minutes=index, seconds=30)).isoformat(),
                    realized_net_r=1.0,
                ),
                BASE + timedelta(hours=3),
            )
        )
    for index, parent in enumerate(("l-1", "l-2")):
        entry = _fill_values(
            f"e-{parent}", parent, "entry", risk=10.0,
            observed_at=BASE + timedelta(hours=1, minutes=index),
        )
        exit_fill = _fill_values(
            f"x-{parent}", parent, "protect", price=90.0, realized_pnl=-10.0, risk=10.0,
            net_pnl=-10.0, close_reason="protective_stop",
            observed_at=BASE + timedelta(hours=1, minutes=index, seconds=30),
        )
        fills.extend((entry, exit_fill))
        reviews.append(
            (
                parent,
                _payload(
                    closed_at=(BASE + timedelta(hours=1, minutes=index, seconds=30)).isoformat(),
                    realized_net_r=-1.0,
                ),
                BASE + timedelta(hours=3),
            )
        )
    runtime_db = _runtime_db(tmp_path, fills, campaign_tables=campaign_tables)
    if with_campaign and campaign_tables:
        _record_campaign(runtime_db, "C1", winners, fills_by_parent, cash=cash)
    return {
        "learning_db": _learning_db(tmp_path, reviews),
        "runtime_db": runtime_db,
        "risk_db": tmp_path / "risk_decisions.sqlite3",
        "cutoff": BASE + timedelta(hours=6),
    }


# ── 캠페인 등급 (A2 검수 S0 #5) ──────────────────────────────────────────────────────


def test_a_winning_campaign_split_into_100_parents_stays_one_episode(tmp_path):
    """검수 반례: C 만 부모 100 개로 쪼개면 평균R −0.333 → +0.961, 승률 33.3 → 98.0% 였다."""
    loaded = sa.load_episodes(**_campaign_split_fixture(tmp_path, cash=100.0))
    # 리스크 판정 원장만 없는 fixture — 그 부재는 사유로 남고 나머지 원장은 정상이다.
    assert set(loaded["errors"]) == {"risk_decisions"}, loaded["errors"]
    metrics = sa.episode_metrics(loaded["episodes"])

    assert metrics["episodes"] == 3, "표본은 캠페인 1 + 포지션 2 다 — 부모 102 개가 아니다"
    assert metrics["net_cash_total"] == pytest.approx(80.0)
    assert metrics["avg_net_r"] == pytest.approx(-1.0 / 3.0)
    assert metrics["win_rate"] == pytest.approx(1.0 / 3.0)

    campaign = next(e for e in loaded["episodes"] if e["grain"] == sa.CAMPAIGN_GRAIN)
    assert campaign["campaign_id"] == "C1"
    assert len(campaign["position_ids"]) == 100
    assert campaign["net_cash"] == pytest.approx(100.0)
    assert campaign["risk_cash"] == pytest.approx(100.0)
    assert campaign["net_r"] == pytest.approx(1.0)
    # 캠페인 등급의 현금·위험은 학습층 reducer 가 준 값이다(여기서 만든 R 식이 아니다).
    assert campaign["economics_source"] == "campaign_attribution"
    assert campaign["fill_count"] == 200
    assert dict(sorted((row["grain"], row["count"]) for row in metrics["grain_counts"])) == {
        sa.CAMPAIGN_GRAIN: 1,
        sa.POSITION_GRAIN: 2,
    }


def test_the_same_ledger_without_a_campaign_relation_is_honestly_position_grain(tmp_path):
    """관계를 증언하는 원장이 없으면 부모 1개 = 표본 1개다 — 관계를 지어내지 않는다."""
    loaded = sa.load_episodes(**_campaign_split_fixture(tmp_path, with_campaign=False))
    metrics = sa.episode_metrics(loaded["episodes"])
    assert metrics["episodes"] == 102
    assert metrics["avg_net_r"] == pytest.approx(98.0 / 102.0)
    assert metrics["win_rate"] == pytest.approx(100.0 / 102.0)
    assert {e["grain"] for e in loaded["episodes"]} == {sa.POSITION_GRAIN}
    # 현금 합계는 등급과 무관하게 같다 — 바뀌는 것은 **표본 수**뿐이다.
    assert metrics["net_cash_total"] == pytest.approx(80.0)


def test_a_ledger_without_campaign_tables_at_all_still_loads(tmp_path):
    loaded = sa.load_episodes(
        **_campaign_split_fixture(tmp_path, campaign_tables=False, with_campaign=False)
    )
    assert len(loaded["episodes"]) == 102
    assert {e["grain"] for e in loaded["episodes"]} == {sa.POSITION_GRAIN}


def test_a_campaign_without_settled_cash_keeps_campaign_grain_and_says_why(tmp_path):
    """학습층 계약이 불가해도 **등급은 캠페인**이다 — 포지션으로 되돌리면 S0 이 되살아난다."""
    loaded = sa.load_episodes(**_campaign_split_fixture(tmp_path, cash=None))
    campaign = next(e for e in loaded["episodes"] if e["grain"] == sa.CAMPAIGN_GRAIN)
    assert campaign["economics_source"] == "fill_rollup"
    assert campaign["economics_reason"], "대체 경로는 사유를 달고 나와야 한다"
    assert campaign["net_cash"] == pytest.approx(100.0)
    assert campaign["net_r"] == pytest.approx(1.0)
    assert sa.episode_metrics(loaded["episodes"])["episodes"] == 3


def test_a_partially_reviewed_campaign_is_right_truncated_not_a_closed_result(tmp_path):
    """부모 하나라도 복기 전이면 그 캠페인은 아직 결과가 아니다(우측 절단)."""
    import sqlite3 as _sqlite3

    args = _campaign_split_fixture(tmp_path, cash=100.0)
    with _sqlite3.connect(args["learning_db"]) as connection:
        connection.execute("DELETE FROM exit_reviews WHERE position_id = 'w-00'")
    loaded = sa.load_episodes(**args)
    assert [e["grain"] for e in loaded["episodes"]] == [sa.POSITION_GRAIN] * 2
    assert [row["position_id"] for row in loaded["open_episodes"]] == ["C1"]
    assert loaded["open_episodes"][0]["fill_count"] == 200


def test_a_campaign_spanning_many_parents_refuses_to_invent_a_capture_ratio(tmp_path):
    """포획률·MAE/MFE 는 포지션 지표다 — 캠페인 등급에서 대표값을 고르지 않고 사유를 낸다."""
    loaded = sa.load_episodes(**_campaign_split_fixture(tmp_path, cash=100.0))
    campaign = next(e for e in loaded["episodes"] if e["grain"] == sa.CAMPAIGN_GRAIN)
    assert campaign["capture"]["ratio"] is None
    assert "캠페인 부모 100개" in campaign["capture"]["reason"]
    for basis in (sa.DECISION_SAMPLED_BASIS, sa.MARK_PATH_BASIS):
        assert campaign["excursion"][basis]["mae_r"] is None
        assert campaign["excursion"][basis]["mfe_r"] is None


# ── PIT 가시성 (A2 검수 S0 #6) ───────────────────────────────────────────────────────


def _visibility_fixture(tmp_path):
    at = BASE
    fills = [
        _fill_values("e-p1", "p1", "entry", risk=10.0, observed_at=at),
        _fill_values(
            "x-p1-now", "p1", "protect", realized_pnl=10.0, risk=10.0, net_pnl=10.0,
            close_reason="protective_stop",
            observed_at=at + timedelta(seconds=1),
            visible_at=at + timedelta(seconds=1),
        ),
        # available_at = T−1s 지만 봉인은 T+1s — T 시점의 지식이 아니다.
        _fill_values(
            "x-p1-future", "p1", "protect", realized_pnl=40.0, risk=10.0, net_pnl=40.0,
            close_reason="protective_stop",
            observed_at=at + timedelta(seconds=2),
            available_at=at + timedelta(minutes=60) - timedelta(seconds=1),
            visible_at=at + timedelta(minutes=60) + timedelta(seconds=1),
        ),
    ]
    unsealed = _fill_values(
        "x-p2", "p2", "protect", realized_pnl=99.0, risk=10.0, net_pnl=99.0,
        close_reason="protective_stop", observed_at=at,
    )
    unsealed["visible_at"] = None  # 미봉인 — 어떤 cutoff 에서도 지식이 아니다
    fills.append(_fill_values("e-p2", "p2", "entry", risk=10.0, observed_at=at))
    fills.append(unsealed)
    reviews = [
        ("p1", _payload(closed_at=(at + timedelta(seconds=2)).isoformat()), at + timedelta(seconds=3)),
        ("p2", _payload(closed_at=(at + timedelta(seconds=2)).isoformat()), at + timedelta(seconds=3)),
    ]
    return {
        "learning_db": _learning_db(tmp_path, reviews),
        "runtime_db": _runtime_db(tmp_path, fills),
        "risk_db": tmp_path / "risk_decisions.sqlite3",
    }


def test_a_fill_sealed_after_the_cutoff_is_invisible_until_it_is_sealed(tmp_path):
    """검수 반례: ``available_at=T−1s``·``visible_at=T+1s`` 인 +10 체결이 7d·30d·all 에 들어갔다."""
    args = _visibility_fixture(tmp_path)
    at = BASE + timedelta(minutes=60)

    before = {e["position_id"]: e for e in sa.load_episodes(**args, cutoff=at)["episodes"]}
    assert before["p1"]["net_cash"] == pytest.approx(10.0), "미봉인 미래 체결은 아직 보이지 않는다"
    assert before["p1"]["fill_count"] == 2

    after = {
        e["position_id"]: e
        for e in sa.load_episodes(**args, cutoff=at + timedelta(seconds=2))["episodes"]
    }
    assert after["p1"]["net_cash"] == pytest.approx(50.0), "봉인 뒤에는 같은 체결이 보인다"
    assert after["p1"]["fill_count"] == 3


def test_an_unsealed_fill_never_enters_any_window(tmp_path):
    args = _visibility_fixture(tmp_path)
    loaded = sa.load_episodes(**args, cutoff=BASE + timedelta(days=400))
    p2 = next(e for e in loaded["episodes"] if e["position_id"] == "p2")
    assert p2["fill_count"] == 1, "``visible_at IS NULL`` 행은 봉인된 적이 없다"
    # 같은 병의 다른 얼굴(#13 클래스): 청산이 안 보이는 종결 에피소드도 본전이 아니라 미상이다.
    assert p2["net_cash"] is None and p2["missing_economics"] == 0
    assert p2["missing_economics_reason"]
    assert sa.episode_metrics([p2])["missing_economics_episodes"] == 1


def test_a_review_sealed_after_the_cutoff_is_not_an_episode_yet(tmp_path):
    reviews = [
        ("late", _payload(closed_at=BASE.isoformat()), BASE + timedelta(hours=2)),
        ("null", _payload(closed_at=BASE.isoformat()), None),
    ]
    args = {
        "learning_db": _learning_db(tmp_path, reviews),
        "runtime_db": _runtime_db(tmp_path, []),
        "risk_db": tmp_path / "risk_decisions.sqlite3",
    }
    assert sa.load_episodes(**args, cutoff=BASE + timedelta(hours=1))["episodes"] == []
    late = sa.load_episodes(**args, cutoff=BASE + timedelta(hours=3))["episodes"]
    assert [e["position_id"] for e in late] == ["late"], "미봉인 복기는 끝까지 표본이 아니다"


def test_cash_observations_after_the_cutoff_do_not_count_towards_its_coverage(tmp_path):
    import sqlite3 as _sqlite3

    at = BASE
    fills = [_fill_values("e-open", "open-1", "entry", risk=10.0, observed_at=at)]
    runtime_db = _runtime_db(tmp_path, fills)
    future = (at + timedelta(hours=5)).timestamp()
    with _sqlite3.connect(runtime_db) as connection:
        connection.execute(
            "INSERT INTO position_cash_observations_v1 (observation_id, position_id, "
            "attempted_at, available_at, written_at, visible_at, payload_json, payload_digest) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("obs-future", "open-1", future, future, future, future, "{}", "d"),
        )
    args = {
        "learning_db": _learning_db(tmp_path, []),
        "runtime_db": runtime_db,
        "risk_db": tmp_path / "risk_decisions.sqlite3",
    }
    now = sa.load_episodes(**args, cutoff=at + timedelta(hours=1))
    assert now["cash_path_positions_24h"] == 0
    assert now["open_episodes"][0]["has_cash_path"] is False

    later = sa.load_episodes(**args, cutoff=at + timedelta(hours=6))
    assert later["cash_path_positions_24h"] == 1
    assert later["open_episodes"][0]["has_cash_path"] is True


# ── 철회된 capture (A2 검수 S0 #7) ───────────────────────────────────────────────────


def _capture_payload(**over):
    payload = {
        "capture_metric_version": "cash_capture.v2",
        "capture_status": "available",
        "capture_basis": "position_lifecycle_net_cash_quote",
        "capture_coverage": "sample_grid_complete",
        "capture_reason": "reconciled_sample_grid",
        "capture_terminal_net_pnl": 6.0,
        "capture_ratio": 0.6,
        "capture_peak_net_pnl": 10.0,
        "capture_path_basis": "observed_book_taker_samples",
        "capture_knowledge_basis": "reconciled_as_of",
        "capture_sample_count": 4,
        "capture_expected_sample_count": 4,
        "capture_max_gap_seconds": 30.0,
        "capture_source_digest": "a" * 64,
        "capture_quote_asset": "USDT",
    }
    payload.update(over)
    return payload


def _withdrawn_capture():
    return _capture_payload(
        capture_status="unavailable",
        capture_coverage="sampled_incomplete",
        capture_reason="cash_path_gap",
        capture_ratio=None,
        capture_terminal_net_pnl=None,
        capture_peak_net_pnl=None,
    )


def _record_supplement(learning_db, position_id, payload, *, at):
    """실 supplement 계약 그대로 — digest 도 원장 함수로 만든다(형식을 지어내지 않는다)."""
    import json
    import sqlite3 as _sqlite3

    from auto_trade.storage.effect_store import cash_path_digest
    from auto_trade.research.learn.attribution import validate_cash_capture_v2

    validate_cash_capture_v2(payload)
    code_digest = "test-supplement-code"
    revision_id = cash_path_digest([position_id, payload, code_digest])
    with _sqlite3.connect(learning_db) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS cash_capture_supplements_v2 ("
            "revision_id TEXT PRIMARY KEY, position_id TEXT NOT NULL, prior_revision_id TEXT, "
            "recorded_at REAL NOT NULL, visible_at REAL, code_digest TEXT NOT NULL, "
            "payload_json TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO cash_capture_supplements_v2 VALUES (?,?,?,?,?,?,?)",
            (revision_id, position_id, None, at.timestamp(), at.timestamp(), code_digest,
             json.dumps(payload, sort_keys=True, allow_nan=False)),
        )


def test_a_withdrawn_capture_stops_being_a_measured_sample(tmp_path):
    """검수 반례: 원본 ``.6`` 이 supplement 로 철회돼도 U7 이 ``.6``·``n_with_capture=1`` 을 유지했다."""
    review = _payload(closed_at=(BASE + timedelta(minutes=1)).isoformat(), **_capture_payload())
    args = {
        "learning_db": _learning_db(tmp_path, [("p1", review, BASE + timedelta(minutes=2))]),
        "runtime_db": _runtime_db(
            tmp_path,
            [
                _fill_values("e-p1", "p1", "entry", risk=10.0),
                _fill_values("x-p1", "p1", "protect", realized_pnl=6.0, risk=10.0, net_pnl=6.0,
                             close_reason="protective_stop",
                             observed_at=BASE + timedelta(minutes=1)),
            ],
        ),
        "risk_db": tmp_path / "risk_decisions.sqlite3",
    }
    before = sa.load_episodes(**args, cutoff=BASE + timedelta(hours=1))
    assert sa.episode_metrics(before["episodes"])["n_with_capture"] == 1
    assert before["episodes"][0]["capture"]["ratio"] == pytest.approx(0.6)

    _record_supplement(
        args["learning_db"], "p1", _withdrawn_capture(), at=BASE + timedelta(minutes=30)
    )
    after = sa.load_episodes(**args, cutoff=BASE + timedelta(hours=1))
    metrics = sa.episode_metrics(after["episodes"])
    assert metrics["n_with_capture"] == 0, "철회된 포획률은 측정 표본이 아니다"
    assert metrics["capture_ratio_median"] is None
    assert after["episodes"][0]["capture"]["ratio"] is None
    assert after["episodes"][0]["capture"]["reason"] == "cash_path_gap"

    # 보충 전 cutoff 로 조회하면 여전히 .6 이다 — 과거 조회가 미래 철회를 읽지 않는다(PIT).
    earlier = sa.load_episodes(**args, cutoff=BASE + timedelta(minutes=10))
    assert earlier["episodes"][0]["capture"]["ratio"] == pytest.approx(0.6)


def test_a_missing_learning_ledger_is_a_reason_not_an_empty_table(tmp_path):
    loaded = sa.load_episodes(
        learning_db=tmp_path / "nope.sqlite3",
        runtime_db=tmp_path / "nope2.sqlite3",
        risk_db=tmp_path / "nope3.sqlite3",
        cutoff=BASE,
    )
    assert loaded["episodes"] == []
    assert loaded["errors"]["exit_reviews"]
    assert loaded["errors"]["shadow_account_fills"]


def test_an_economic_revision_applies_only_once_it_is_visible(tmp_path):
    """경제값 개정도 가시시각을 지킨다 — cutoff 이후에 봉인된 개정은 그 시점의 지식이 아니다."""
    import sqlite3 as _sqlite3

    at = BASE
    fills = [
        _fill_values("e-r1", "r1", "entry", risk=10.0, observed_at=at),
        _fill_values(
            "x-r1", "r1", "protect", realized_pnl=6.0, risk=10.0, net_pnl=6.0,
            close_reason="protective_stop", observed_at=at + timedelta(seconds=1),
        ),
    ]
    runtime_db = _runtime_db(tmp_path, fills)
    later = at + timedelta(hours=2)
    with _sqlite3.connect(runtime_db) as connection:
        connection.execute(
            "INSERT INTO shadow_fill_economics_revisions_v1 (revision_id, event_id, position_id, "
            "prior_economics_digest, economics_digest, allocated_funding_quote, net_pnl, net_r, "
            "funding_complete, source_settlement_digest, available_at, written_at, visible_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("rev-1", "x-r1", "r1", "digest-x-r1", "digest-x-r1-v2", -1.0, 5.0, 0.5, 1,
             "settle-1", later.isoformat(), later.isoformat(), later.timestamp()),
        )
    args = {
        "learning_db": _learning_db(
            tmp_path,
            [("r1", _payload(closed_at=(at + timedelta(seconds=1)).isoformat()), at + timedelta(seconds=2))],
        ),
        "runtime_db": runtime_db,
        "risk_db": tmp_path / "risk_decisions.sqlite3",
    }
    before = sa.load_episodes(**args, cutoff=at + timedelta(hours=1))["episodes"][0]
    assert before["net_cash"] == pytest.approx(6.0)
    assert before["funding_cash"] == pytest.approx(0.0)

    after = sa.load_episodes(**args, cutoff=at + timedelta(hours=3))["episodes"][0]
    assert after["net_cash"] == pytest.approx(5.0), "봉인된 개정이 그 시점의 경제값이다"
    assert after["funding_cash"] == pytest.approx(-1.0)


def test_an_unknown_exit_reason_does_not_dilute_the_invalidation_rate():
    """``win_rate`` 와 같은 규칙 — 모르는 청산 사유는 '무효화 아님'이 아니라 미측정이다."""
    episodes = _series([1.0] * 3, reason="manage:structural_invalidation") + [
        _episode(
            "unknown",
            net_cash=1.0,
            closed=BASE + timedelta(hours=9),
            fills=[_fill("protect", 1.0, risk=50.0, close_reason=None)],
        )
    ]
    metrics = sa.episode_metrics(episodes)
    assert metrics["invalidation_measured"] == 3
    assert metrics["invalidation_rate"] == pytest.approx(1.0)


def test_open_campaign_rows_say_how_many_parents_they_stand_for(tmp_path):
    import sqlite3 as _sqlite3

    args = _campaign_split_fixture(tmp_path, cash=100.0)
    with _sqlite3.connect(args["learning_db"]) as connection:
        connection.execute("DELETE FROM exit_reviews WHERE position_id = 'w-00'")
    loaded = sa.load_episodes(**args)
    view = sa.analytics_view(
        loaded["episodes"], cutoff=args["cutoff"], open_episodes=loaded["open_episodes"]
    )
    row = view["open_episodes"]["rows"][0]
    assert row["grain"] == sa.CAMPAIGN_GRAIN and row["position_count"] == 100


def test_every_episode_declares_where_its_cash_came_from():
    """소비자가 ``economics_source`` 를 읽어도 등급에 따라 KeyError 가 나지 않는다(§3-J)."""
    episode = _episode("p1", net_cash=10.0)
    assert episode["economics_source"] == "fill_rollup"
    assert episode["economics_reason"] is None
    assert episode["grain"] == sa.POSITION_GRAIN
    assert episode["campaign_id"] is None and episode["position_ids"] == ["p1"]


# ── 미체결 주문이 남은 캠페인 / 캠페인 전체 시간 (A3 검수 S1 #1 · S2 #9) ────────────────


def _record_order(
    runtime_db,
    client_order_id,
    *,
    scenario_id,
    leg_id,
    symbol="BTCUSDT",
    action="entry",
    order_quantity=1.0,
    filled_quantity=1.0,
    effect_state="terminal",
    projection_status="filled",
    campaign_id=None,
    at=BASE,
):
    """실 execution-plane 스키마 그대로 주문 1건 — ``_campaign_order_coverage`` 가 읽는 전부.

    ``campaign_id`` 를 주면 ``campaign_order_bindings_v1`` 도 남긴다(진입/ADD 소유권은 바인딩,
    청산 소유권은 ``position_identity`` 로 판정되기 때문).
    """
    import sqlite3 as _sqlite3

    stamp = at.timestamp()
    with _sqlite3.connect(runtime_db) as connection:
        connection.execute(
            "INSERT INTO execution_order_facts (client_order_id, scenario_id, leg_id, symbol, "
            "position_side, leverage, order_kind, order_quantity, initial_risk_cash, prepared_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (client_order_id, scenario_id, leg_id, symbol, "long", 1, "market",
             order_quantity, 1.0, at.isoformat()),
        )
        connection.execute(
            "INSERT INTO effect_approvals (approval_id, client_order_id, payload_digest, "
            "reservation_id, state, reason) VALUES (?,?,?,?,?,?)",
            (f"ap-{client_order_id}", client_order_id, f"pd-{client_order_id}", None,
             "approved", "ok"),
        )
        connection.execute(
            "INSERT INTO effect_outbox (effect_id, approval_id, client_order_id, payload_digest, "
            "state, action, reason) VALUES (?,?,?,?,?,?,?)",
            (f"ef-{client_order_id}", f"ap-{client_order_id}", client_order_id,
             f"pd-{client_order_id}", effect_state, action, "ok"),
        )
        connection.execute(
            "INSERT INTO execution_projections (client_order_id, requested_quantity, status, "
            "cumulative_filled_quantity, protected_quantity, last_source_sequence, "
            "execution_event_digests, protection_event_digests, active_protection_quantities, "
            "retired_protection_ids, close_position) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (client_order_id, order_quantity, projection_status, filled_quantity, 0.0, 1,
             "[]", "[]", "{}", "[]", 0),
        )
        # ``(client_order_id, transition_ordinal)`` 이 UNIQUE 라 kind 마다 순번을 달리 준다.
        for ordinal, (kind, state) in enumerate(
            (
                ("approval", "approved"),
                ("effect", effect_state),
                ("execution_projection", projection_status),
            ),
            start=1,
        ):
            connection.execute(
                "INSERT INTO effect_transitions_v1 (transition_id, entity_kind, entity_id, "
                "client_order_id, from_state, to_state, source_event_id, source_digest, "
                "event_observed_at, available_at, written_at, visible_at, transition_ordinal, "
                "schema_version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"tr-{client_order_id}-{kind}", kind, f"{kind}-{client_order_id}",
                 client_order_id, None, state, f"src-{client_order_id}-{kind}",
                 f"sd-{client_order_id}-{kind}", stamp, stamp, stamp, stamp, ordinal, 1),
            )
        if campaign_id is not None:
            connection.execute(
                "INSERT INTO campaign_order_bindings_v1 (client_order_id, trade_campaign_id, "
                "layer_id, binding_digest, written_at, visible_at) VALUES (?,?,?,?,?,?)",
                (client_order_id, campaign_id, f"{campaign_id}:{leg_id}",
                 f"bd-{client_order_id}", stamp, stamp),
            )


def _two_parent_campaign(tmp_path, *, pending_second_leg, spans):
    """캠페인 C1 = 부모 2개. ``spans`` = 부모별 (opened, closed).

    ``pending_second_leg`` 이면 두 번째 부모는 **체결 0 + 미체결 진입 주문 1건**이다.
    """
    campaign_id = "C1"
    scenario_id = f"scn-{campaign_id}"
    parents = [f"{scenario_id}:leg-{index + 1}:BTCUSDT:long" for index in range(2)]
    fills: list[dict] = []
    fills_by_parent: dict[str, list[dict]] = {}
    reviews: list[tuple] = []
    cash = 0.0
    for index, parent in enumerate(parents):
        opened, closed = spans[index]
        if pending_second_leg and index == 1:
            fills_by_parent[parent] = []
            continue
        entry = _fill_values(
            f"e{index}", parent, "entry", risk=10.0, observed_at=opened,
        )
        entry["client_order_id"] = f"co-e{index}"
        exit_fill = _fill_values(
            f"x{index}", parent, "protect", price=110.0, realized_pnl=10.0, risk=10.0,
            net_pnl=10.0, close_reason="protective_stop", observed_at=closed,
        )
        exit_fill["client_order_id"] = f"co-x{index}"
        fills_by_parent[parent] = [entry, exit_fill]
        fills.extend((entry, exit_fill))
        cash += 10.0
        reviews.append(
            (
                parent,
                _payload(
                    opened_at=opened.isoformat(),
                    closed_at=closed.isoformat(),
                    holding_seconds=(closed - opened).total_seconds(),
                    realized_net_r=1.0,
                ),
                closed + timedelta(minutes=1),
            )
        )
    runtime_db = _runtime_db(tmp_path, fills)
    _record_campaign(runtime_db, campaign_id, parents, fills_by_parent, cash=cash)
    for index, parent in enumerate(parents):
        if pending_second_leg and index == 1:
            _record_order(
                runtime_db, f"co-e{index}", scenario_id=scenario_id, leg_id=f"leg-{index + 1}",
                action="entry", order_quantity=1.0, filled_quantity=0.0,
                effect_state="ready", projection_status="new", campaign_id=campaign_id,
            )
            continue
        _record_order(
            runtime_db, f"co-e{index}", scenario_id=scenario_id, leg_id=f"leg-{index + 1}",
            action="entry", campaign_id=campaign_id,
        )
        _record_order(
            runtime_db, f"co-x{index}", scenario_id=scenario_id, leg_id=f"leg-{index + 1}",
            action="protect",
        )
    return {
        "learning_db": _learning_db(tmp_path, reviews),
        "runtime_db": runtime_db,
        "risk_db": tmp_path / "risk_decisions.sqlite3",
        "cutoff": BASE + timedelta(hours=12),
    }


def test_the_reducer_reports_the_pending_order_for_this_fixture(tmp_path):
    """fixture 가 진짜 검수 반례인지부터 원장으로 확인한다(추정으로 테스트를 세우지 않는다)."""
    from auto_trade.storage.effect_store import SqliteEffectStore

    args = _two_parent_campaign(
        tmp_path,
        pending_second_leg=True,
        spans=[(BASE, BASE + timedelta(hours=4)), (BASE, BASE + timedelta(hours=4))],
    )
    reader = SqliteEffectStore(args["runtime_db"], initialize=False, read_only=True)
    try:
        campaign = reader.read_trade_campaigns(as_of=args["cutoff"])[0]
        fills = reader.read_shadow_fills(as_of=args["cutoff"])
    finally:
        reader.close()
    by_position: dict = {}
    for record in fills:
        by_position.setdefault(str(record.position_id), []).append(record)

    assert campaign["order_coverage_complete"] is True
    assert campaign["pending_order_ids"] == ("co-e1",)
    attribution, reason = sa._campaign_economics(campaign, by_position, cutoff=args["cutoff"])
    assert reason is None, reason
    assert attribution.sample_count == 0
    assert attribution.reasons == ("orders_pending",)


def test_a_campaign_with_a_pending_entry_order_is_not_a_closed_result(tmp_path):
    """검수 반례: 종결 p1 + 미체결 진입이 남은 p2 → 화면은 종결 1·미종결 0·승률 100% 였다."""
    args = _two_parent_campaign(
        tmp_path,
        pending_second_leg=True,
        spans=[(BASE, BASE + timedelta(hours=4)), (BASE, BASE + timedelta(hours=4))],
    )
    loaded = sa.load_episodes(**args)

    assert loaded["episodes"] == [], "아직 체결될 수 있는 캠페인은 결과가 아니다"
    assert [row["position_id"] for row in loaded["open_episodes"]] == ["C1"]
    open_row = loaded["open_episodes"][0]
    assert open_row["grain"] == sa.CAMPAIGN_GRAIN
    assert "co-e1" in (open_row.get("open_reason") or ""), open_row
    metrics = sa.episode_metrics(loaded["episodes"])
    assert metrics["episodes"] == 0 and metrics["win_rate"] is None


def test_a_campaign_with_no_pending_orders_is_still_a_closed_result(tmp_path):
    """미체결이 없으면 종결이다 — pending 검사가 종결 표를 통째로 비우면 안 된다(§3-O⑤)."""
    args = _two_parent_campaign(
        tmp_path,
        pending_second_leg=False,
        spans=[(BASE, BASE + timedelta(hours=4)), (BASE, BASE + timedelta(hours=4))],
    )
    loaded = sa.load_episodes(**args)
    assert loaded["open_episodes"] == []
    assert [episode["position_id"] for episode in loaded["episodes"]] == ["C1"]
    episode = loaded["episodes"][0]
    assert episode["grain"] == sa.CAMPAIGN_GRAIN
    assert episode["campaign_pending_orders"] == []
    assert episode["campaign_sample_count"] == 1
    assert sa.episode_metrics(loaded["episodes"])["win_rate"] == pytest.approx(1.0)


def test_a_campaign_reports_its_full_span_not_the_last_parents(tmp_path):
    """검수 반례: p1 00:00→04:00, p2 03:00→04:00 이 03:00 시작·60분으로 표시됐다."""
    args = _two_parent_campaign(
        tmp_path,
        pending_second_leg=False,
        spans=[
            (BASE, BASE + timedelta(hours=4)),
            (BASE + timedelta(hours=3), BASE + timedelta(hours=4)),
        ],
    )
    episode = sa.load_episodes(**args)["episodes"][0]

    assert episode["opened_at"] == BASE.isoformat(), "캠페인은 첫 부모가 열린 때 시작한다"
    assert episode["closed_at"] == (BASE + timedelta(hours=4)).isoformat()
    assert episode["hold_minutes"] == pytest.approx(240.0)
    # 세션 버킷도 캠페인 시작 시각을 따른다 — representative 의 시작이 아니다.
    assert episode["session_bucket"] == sa.session_bucket(BASE)


def test_a_position_grain_episode_still_quotes_the_bots_own_holding_seconds():
    """포지션 등급은 원장의 ``holding_seconds`` 인용 그대로다(캠페인 span 규칙 전이 금지)."""
    episode = sa.build_episode(
        _payload(holding_seconds=90.0),
        position_id="p1",
        fills=[_fill("protect", 1.0, risk=10.0, close_reason="x")],
        family="f1",
    )
    assert episode["hold_minutes"] == pytest.approx(1.5)


def test_a_campaign_whose_position_is_not_flat_is_not_a_closed_result(tmp_path):
    """미체결 주문이 없어도 **물리적으로 평평하지 않으면** 결과가 아니다.

    부분청산만 된 캠페인(진입 2 · 청산 1)은 잔량과 잔존 위험이 남아 있어 귀속 reducer 가
    ``state='partial'`` 을 낸다. 복기 행이 있다는 것만으로 종결로 세면 아직 살아 있는 포지션의
    중간 손익이 완결 결과로 집계된다.
    """
    campaign_id = "C2"
    scenario_id = f"scn-{campaign_id}"
    parent = f"{scenario_id}:leg-1:BTCUSDT:long"
    closed_at = BASE + timedelta(hours=2)
    entry = _fill_values(f"e-{campaign_id}", parent, "entry", quantity=2.0, risk=10.0)
    entry["client_order_id"] = "co-pe"
    partial_exit = _fill_values(
        f"x-{campaign_id}", parent, "protect", quantity=1.0, price=110.0, realized_pnl=5.0,
        risk=5.0, net_pnl=5.0, close_reason="protective_stop", observed_at=closed_at,
    )
    partial_exit["client_order_id"] = "co-px"
    runtime_db = _runtime_db(tmp_path, [entry, partial_exit])
    _record_campaign(
        runtime_db, campaign_id, [parent], {parent: [entry, partial_exit]}, cash=5.0
    )
    _record_order(
        runtime_db, "co-pe", scenario_id=scenario_id, leg_id="leg-1", action="entry",
        order_quantity=2.0, filled_quantity=2.0, campaign_id=campaign_id,
    )
    _record_order(
        runtime_db, "co-px", scenario_id=scenario_id, leg_id="leg-1", action="protect",
        order_quantity=1.0, filled_quantity=1.0,
    )
    args = {
        "learning_db": _learning_db(
            tmp_path,
            [(parent, _payload(closed_at=closed_at.isoformat()), closed_at + timedelta(minutes=1))],
        ),
        "runtime_db": runtime_db,
        "risk_db": tmp_path / "risk_decisions.sqlite3",
        "cutoff": BASE + timedelta(hours=12),
    }
    loaded = sa.load_episodes(**args)

    assert loaded["episodes"] == []
    open_row = loaded["open_episodes"][0]
    assert open_row["position_id"] == campaign_id
    assert open_row["pending_order_ids"] == [], "미체결 주문 때문이 아니라 잔량 때문이다"
    assert "state=partial" in open_row["open_reason"], open_row["open_reason"]
    assert open_row["campaign_sample_count"] == 0
