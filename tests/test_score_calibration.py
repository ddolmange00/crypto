"""점수 캘리브레이션 측정기 — 조인·PIT·통계 계약 테스트.

검증하는 계약:

* 순위상관은 **동점 평균 순위**로 계산되고, 한쪽이 상수면 0 이 아니라 **미정의(None)** 다.
* 단조 관계를 심으면 ρ ≈ 1 이고 상위 분위 평균 R > 하위 분위 평균 R.
* **PIT(무미래참조)**: ``visible_at`` 이 ``--as-of`` 이후인 청산은 짝짓지 않는다(제외 카운트로
  드러난다). 점수보다 먼저 알려진 결과도 제외한다.
* 짝 못 지은 시나리오·미매칭 청산이 리포트에 그대로 남아 **짝지어진 부분집합을 모집단으로
  오독하지 못하게** 한다.
* 표본 < ``--min-paired`` 면 ``sample_insufficient`` 가 참이다.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _path in (PROJECT_ROOT / "scripts" / "analysis", PROJECT_ROOT / "scripts" / "ops"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import score_calibration as calibration  # noqa: E402

AS_OF = datetime(2026, 9, 5, 0, 0, tzinfo=timezone.utc)
OPENED = AS_OF - timedelta(days=2)


# ── 픽스처 원장 (실 스키마의 **사용 컬럼**만 재현) ─────────────────────────────────


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    return connection


def _make_scan(data_dir: Path, rows=()) -> Path:
    """``rows`` = (scenario_id, strategy_id, group_scores dict, available_at datetime)."""
    path = data_dir / "scan_dispositions.sqlite3"
    connection = _connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE scan_dispositions ("
            " seq INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, strategy_id TEXT, side TEXT,"
            " style TEXT, regime TEXT, disposition TEXT, reason TEXT, first_scenario_id TEXT,"
            " first_group_scores_json TEXT, first_observed_at REAL, first_available_at REAL)"
        )
        connection.executemany(
            "INSERT INTO scan_dispositions ("
            " symbol, strategy_id, side, style, regime, disposition, reason,"
            " first_scenario_id, first_group_scores_json, first_observed_at, first_available_at"
            ") VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    "BTCUSDT", strategy, "long", "swing", "trend", "candidate", "ok",
                    scenario_id, json.dumps(scores),
                    available_at.timestamp(), available_at.timestamp(),
                )
                for scenario_id, strategy, scores, available_at in rows
            ],
        )
    connection.close()
    return path


def _make_learning(data_dir: Path, rows=()) -> Path:
    """``rows`` = (position_id, realized_net_r, visible_at datetime|None)."""
    path = data_dir / "learning.sqlite3"
    connection = _connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE exit_reviews ("
            " position_id TEXT PRIMARY KEY, symbol TEXT, closed_at TEXT, reviewed_at TEXT,"
            " verdict TEXT, regret_kind TEXT, realized_net_r REAL, markout_final_r REAL,"
            " payload_json TEXT, visible_at TEXT)"
        )
        connection.executemany(
            "INSERT INTO exit_reviews VALUES (?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    position_id, "BTCUSDT", OPENED.isoformat(), OPENED.isoformat(),
                    "acceptable", "none", net_r, None, "{}",
                    None if visible_at is None else visible_at.isoformat(),
                )
                for position_id, net_r, visible_at in rows
            ],
        )
    connection.close()
    return path


def _monotone_dataset(count: int = 40, *, visible_at=None):
    """점수가 높을수록 실현 R 이 높은 **완전 단조** 표본 — ρ = 1 이어야 한다."""
    visible = visible_at or (AS_OF - timedelta(hours=1))
    scan_rows = []
    exit_rows = []
    for index in range(count):
        scenario_id = f"scenario-{index:04d}"
        score = index / float(count)
        scan_rows.append((scenario_id, "A_pullback_swing", {"structure": score}, OPENED))
        exit_rows.append((f"{scenario_id}:leg1:BTCUSDT:long", -1.0 + index * 0.1, visible))
    return scan_rows, exit_rows


def _report(tmp_path, scan_rows, exit_rows, **kwargs):
    _make_scan(tmp_path, scan_rows)
    _make_learning(tmp_path, exit_rows)
    return calibration.build_report(as_of=AS_OF, data_dir=tmp_path, **kwargs)


# ── 통계 원시 (외부 의존 0) ────────────────────────────────────────────────────────


def test_average_ranks_share_the_mean_rank_across_ties():
    assert calibration.average_ranks([10.0, 20.0, 30.0]) == [1.0, 2.0, 3.0]
    # 동점 2개가 2·3 위를 나눠 가진다 -> 둘 다 2.5
    assert calibration.average_ranks([10.0, 20.0, 20.0, 40.0]) == [1.0, 2.5, 2.5, 4.0]
    assert calibration.average_ranks([5.0, 5.0, 5.0]) == [2.0, 2.0, 2.0]


def test_spearman_is_rank_based_and_undefined_on_a_constant_series():
    xs = [1.0, 2.0, 3.0, 4.0]
    assert calibration.spearman(xs, [10.0, 20.0, 30.0, 40.0]) == pytest.approx(1.0)
    assert calibration.spearman(xs, [40.0, 30.0, 20.0, 10.0]) == pytest.approx(-1.0)
    # 비선형이어도 순위가 같으면 1 (Pearson 과 다른 점 — 순위상관을 쓴 이유).
    assert calibration.spearman(xs, [1.0, 4.0, 900.0, 10_000.0]) == pytest.approx(1.0)
    # 상수 계열은 상관이 **미정의**다 — 0 으로 위장하지 않는다.
    assert calibration.spearman(xs, [7.0, 7.0, 7.0, 7.0]) is None
    assert calibration.spearman([1.0], [1.0]) is None


def test_quantile_table_refuses_to_fake_bins_on_a_small_sample():
    thin = calibration.quantile_table([(float(i), float(i)) for i in range(9)])
    assert thin["available"] is False
    assert "표본 부족" in thin["reason"]

    table = calibration.quantile_table([(float(i), float(i)) for i in range(40)])
    assert table["available"] is True
    assert [row["n"] for row in table["bins"]] == [8, 8, 8, 8, 8]
    assert table["bins"][0]["mean_net_r"] < table["bins"][-1]["mean_net_r"]


# ── 조인 + 집계 ────────────────────────────────────────────────────────────────────


def test_a_monotone_relation_is_recovered_end_to_end(tmp_path):
    scan_rows, exit_rows = _monotone_dataset(40)
    report = _report(tmp_path, scan_rows, exit_rows)

    assert report["population"]["paired"] == 40
    assert report["sample_insufficient"] is False
    group = report["by_group"][0]
    assert group["group"] == "structure"
    assert group["n"] == 40
    assert group["spearman"] == pytest.approx(1.0)
    assert group["sample_insufficient"] is False
    bins = group["quantiles"]["bins"]
    assert len(bins) == 5
    assert bins[-1]["mean_net_r"] > bins[0]["mean_net_r"]
    assert bins[-1]["hit_rate"] == pytest.approx(1.0)
    # 전략 분해도 같은 표본을 본다(단일 전략 데이터셋).
    assert [item["strategy_id"] for item in group["by_strategy"]] == ["A_pullback_swing"]
    assert group["by_strategy"][0]["n"] == 40


def test_an_outcome_not_yet_visible_at_the_cut_is_never_joined(tmp_path):
    """PIT: ``visible_at > as_of`` 인 청산은 짝짓지 않고, 제외됐다는 사실을 리포트에 남긴다."""
    scan_rows, exit_rows = _monotone_dataset(40)
    # 마지막 결과만 컷 이후에 알려진 것으로 바꾼다(= 그 시점엔 존재하지 않은 정보).
    hidden_id, hidden_r, _ = exit_rows[-1]
    exit_rows[-1] = (hidden_id, hidden_r, AS_OF + timedelta(seconds=1))
    report = _report(tmp_path, scan_rows, exit_rows)

    assert report["population"]["paired"] == 39
    assert report["population"]["outcomes_excluded_not_yet_visible"] == 1
    assert report["population"]["scenarios_unpaired"] == 1
    assert hidden_r == pytest.approx(2.9)  # 가장 좋은 결과가 빠졌다
    assert report["by_group"][0]["n"] == 39
    assert report["by_group"][0]["mean_net_r"] < 0.95  # 미래 결과가 평균을 끌어올리지 못한다


def test_a_sealed_but_null_visibility_row_is_excluded(tmp_path):
    """``visible_at IS NULL`` = 아직 지식시각이 봉인되지 않음 -> 운영 PIT 질의와 동일하게 제외."""
    scan_rows, exit_rows = _monotone_dataset(40)
    exit_rows[0] = (exit_rows[0][0], exit_rows[0][1], None)
    report = _report(tmp_path, scan_rows, exit_rows)

    assert report["population"]["paired"] == 39
    assert report["population"]["outcomes_excluded_not_yet_visible"] == 1


def test_an_outcome_known_before_its_score_is_dropped_not_credited(tmp_path):
    """점수보다 먼저 알려진 결과는 예측 관계가 아니다 — 조인 오염으로 세고 버린다."""
    scan_rows, exit_rows = _monotone_dataset(40)
    late_scenario, strategy, scores, _ = scan_rows[0]
    scan_rows[0] = (late_scenario, strategy, scores, AS_OF - timedelta(minutes=1))
    exit_rows[0] = (exit_rows[0][0], exit_rows[0][1], AS_OF - timedelta(hours=2))
    report = _report(tmp_path, scan_rows, exit_rows)

    assert report["population"]["pairs_dropped_outcome_precedes_score"] == 1
    assert report["population"]["paired"] == 39


def test_unpaired_scenarios_and_unmatched_exits_stay_visible(tmp_path):
    """짝지어진 부분집합을 모집단으로 읽지 못하게 — 양쪽 잔여를 그대로 낸다."""
    scan_rows = [
        ("scenario-a", "A_pullback_swing", {"structure": 0.5}, OPENED),
        ("scenario-b", "A_pullback_swing", {"structure": 0.9}, OPENED),  # 진입 없음
    ]
    exit_rows = [
        ("scenario-a:leg1:BTCUSDT:long", 1.0, AS_OF - timedelta(hours=1)),
        ("scenario-zzz:leg1:BTCUSDT:long", -1.0, AS_OF - timedelta(hours=1)),  # 점수 없음
    ]
    report = _report(tmp_path, scan_rows, exit_rows)

    assert report["population"]["paired"] == 1
    assert report["population"]["scenarios_with_scores"] == 2
    assert report["population"]["scenarios_unpaired"] == 1
    assert report["population"]["unmatched_exits"] == 1
    assert report["sample_insufficient"] is True
    assert report["by_group"][0]["sample_insufficient"] is True
    assert report["by_group"][0]["spearman"] is None  # n=1 -> 미정의


def test_multiple_legs_of_one_scenario_each_pair_with_that_score(tmp_path):
    scan_rows = [("scenario-a", "A_pullback_swing", {"structure": 0.5, "flow": 0.2}, OPENED)]
    exit_rows = [
        ("scenario-a:leg1:BTCUSDT:long", 1.0, AS_OF - timedelta(hours=1)),
        ("scenario-a:leg2:BTCUSDT:long", -0.5, AS_OF - timedelta(hours=1)),
    ]
    report = _report(tmp_path, scan_rows, exit_rows)

    assert report["population"]["paired"] == 2
    assert report["population"]["scenarios_paired"] == 1
    assert {entry["group"] for entry in report["by_group"]} == {"structure", "flow"}
    assert all(entry["n"] == 2 for entry in report["by_group"])


def test_sample_insufficiency_uses_the_declared_threshold(tmp_path):
    scan_rows, exit_rows = _monotone_dataset(29)
    report = _report(tmp_path, scan_rows, exit_rows)
    assert report["min_paired_for_correlation"] == calibration.MIN_PAIRED_FOR_CORRELATION == 30
    assert report["population"]["paired"] == 29
    assert report["sample_insufficient"] is True
    assert report["by_group"][0]["sample_insufficient"] is True

    relaxed = calibration.build_report(as_of=AS_OF, data_dir=tmp_path, min_paired=10)
    assert relaxed["sample_insufficient"] is False


def test_missing_ledgers_are_reported_as_unavailable_not_as_zero(tmp_path):
    report = calibration.build_report(as_of=AS_OF, data_dir=tmp_path / "nowhere")

    assert report["population"]["available"] is False
    assert report["by_group"] == []
    assert report["unavailable_sections"] == ["population"]
    assert "없음" in report["sources"]["scores"]["reason"]
    assert calibration.render_korean(report).startswith("🎚 점수 캘리브레이션")


def test_the_report_and_cli_write_nothing_to_the_ledgers(tmp_path):
    """읽기 전용 계약 — 원장 파일의 mtime·크기가 리포트 전후로 동일해야 한다."""
    scan_rows, exit_rows = _monotone_dataset(40)
    scan_db = _make_scan(tmp_path, scan_rows)
    learning_db = _make_learning(tmp_path, exit_rows)
    before = {
        path: (path.stat().st_mtime_ns, path.stat().st_size)
        for path in (scan_db, learning_db)
    }

    exit_code = calibration.main(
        ["--data-dir", str(tmp_path), "--format", "text", "--as-of", AS_OF.isoformat()]
    )

    assert exit_code == 0
    assert {
        path: (path.stat().st_mtime_ns, path.stat().st_size)
        for path in (scan_db, learning_db)
    } == before


def test_naive_as_of_is_refused_by_the_report_builder(tmp_path):
    with pytest.raises(ValueError, match="timezone-aware"):
        calibration.build_report(as_of=datetime(2026, 9, 5), data_dir=tmp_path)
