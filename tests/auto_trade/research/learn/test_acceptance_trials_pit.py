from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.research.learn.acceptance import (
    ACCEPTANCE_GATES,
    AcceptanceDisposition,
    AcceptanceMetrics,
    AcceptanceSpec,
    evaluate_acceptance,
    evaluate_partial_acceptance,
)
from auto_trade.research.learn.calibration import CalibrationConfig
from auto_trade.research.learn.point_in_time import FeatureValue, latest_available
from auto_trade.research.learn.trials import (
    TRIAL_MODE_FINAL_HOLDOUT,
    Campaign,
    InMemoryTrialLedger,
    SqliteTrialLedger,
    TrialRecord,
)


NOW = datetime(2026, 7, 16, 12, 0, tzinfo=timezone.utc)


def _holdout_trial(trial_id: str, identity: str, *, campaign: str = "campaign-1") -> TrialRecord:
    """홀드아웃 런의 계보 행 — 이 행은 ``open_final_holdout`` 으로만 원장에 들어간다."""
    return TrialRecord(
        trial_id, campaign, "promotion review", "code", identity, "config", NOW,
        mode=TRIAL_MODE_FINAL_HOLDOUT,
    )


def passing_metrics(**changes: object) -> AcceptanceMetrics:
    values: dict[str, object] = {
        "net_r_lcb": 0.10,
        "profit_factor_lcb": 1.10,
        "dsr_probability": 0.97,
        "pbo": 0.10,
        "bh_q": 0.03,
        "n_eff": 250.0,
        "calendar_days": 365,
        "regime_coverage": 0.90,
        "max_drawdown_fraction": 0.10,
        "expected_shortfall_r": 1.5,
        "max_drawdown_duration_days": 30,
        "worst_core_cell_net_r_lcb": 0.0,
        "base_cost_passed": True,
        "stressed_cost_passed": True,
        "outer_fold_direction_consistent": True,
        "holdout_direction_consistent": True,
        "reported_capacity_notional": 100_000.0,
        "reported_fill_rate": 0.70,
    }
    values.update(changes)
    return AcceptanceMetrics(**values)  # type: ignore[arg-type]


def test_frozen_acceptance_spec_has_stable_digest_and_requires_every_gate() -> None:
    spec = AcceptanceSpec.stage_one_default()
    assert spec.digest == AcceptanceSpec.stage_one_default().digest
    assert evaluate_acceptance(spec, passing_metrics()).disposition is AcceptanceDisposition.ACCEPT

    rejected = evaluate_acceptance(spec, passing_metrics(net_r_lcb=0.0))
    assert rejected.disposition is AcceptanceDisposition.REJECT
    assert "net_r_lcb" in rejected.reasons

    inconclusive = evaluate_acceptance(spec, passing_metrics(n_eff=20.0))
    assert inconclusive.disposition is AcceptanceDisposition.INCONCLUSIVE
    assert "n_eff" in inconclusive.reasons


def test_campaign_and_cell_sample_floors_are_named_apart() -> None:
    """C3 dual-SSOT fix: the two sample floors are different planes, so they carry different names.

    ``AcceptanceSpec.minimum_campaign_n_eff`` (200) gates a ONE-SHOT campaign promotion against an
    untouched holdout; ``CalibrationConfig.minimum_cell_n_eff`` (100) gates the CONTINUOUS per-cell
    graduation arm. They used to share the name ``minimum_n_eff`` with a 10x gap, which read as one
    dial contradicting itself (09_learn/plan.md: 졸업 != AcceptanceSpec 캠페인).
    """
    spec = AcceptanceSpec.stage_one_default()
    assert spec.minimum_campaign_n_eff == 200.0
    assert CalibrationConfig().minimum_cell_n_eff == 100.0
    assert not hasattr(spec, "minimum_n_eff")
    assert not hasattr(CalibrationConfig(), "minimum_n_eff")


def test_cost_stress_and_worst_core_cell_cannot_be_hidden_by_good_aggregate() -> None:
    spec = AcceptanceSpec.stage_one_default()
    result = evaluate_acceptance(
        spec,
        passing_metrics(
            net_r_lcb=1.0,
            stressed_cost_passed=False,
            worst_core_cell_net_r_lcb=-0.5,
        ),
    )

    assert result.disposition is AcceptanceDisposition.REJECT
    assert set(result.reasons) >= {"stressed_cost", "worst_core_cell"}


def test_point_in_time_join_never_returns_future_available_feature() -> None:
    history = (
        FeatureValue("funding", 0.01, NOW - timedelta(minutes=2), NOW - timedelta(minutes=1)),
        FeatureValue("funding", 0.02, NOW - timedelta(seconds=10), NOW + timedelta(seconds=1)),
    )

    selected = latest_available(history, key="funding", decision_at=NOW)
    assert selected.value == 0.01
    with pytest.raises(ValueError, match="no point-in-time feature"):
        latest_available(history[1:], key="funding", decision_at=NOW)


def test_campaign_spec_is_frozen_and_holdout_access_is_one_use() -> None:
    spec = AcceptanceSpec.stage_one_default()
    ledger = InMemoryTrialLedger()
    campaign = Campaign(
        campaign_id="campaign-1",
        acceptance_spec_digest=spec.digest,
        final_holdout_id="holdout-2026-h2",
        registered_at=NOW,
    )
    ledger.register_campaign(campaign)
    ledger.append_trial(
        TrialRecord(
            trial_id="trial-1",
            campaign_id=campaign.campaign_id,
            hypothesis="pullback cost-tail robustness",
            code_digest="code-v1",
            data_digest="data-v1",
            config_digest="config-v1",
            created_at=NOW,
        )
    )

    access = ledger.open_final_holdout(
        _holdout_trial("trial-holdout", "data-identity-1"),
        requested_at=NOW + timedelta(minutes=1),
        reason="candidate selection complete",
        data_identity="data-identity-1",
    )
    assert access.holdout_id == "holdout-2026-h2"
    assert access.trial_id == "trial-holdout"
    with pytest.raises(RuntimeError, match="already accessed"):
        ledger.open_final_holdout(
            _holdout_trial("trial-holdout-2", "data-identity-1"),
            requested_at=NOW + timedelta(minutes=2),
            reason="retune and retry",
            data_identity="data-identity-1",
        )


def test_insufficient_sample_short_circuits_rejection_to_inconclusive() -> None:
    """2026-07-16 검수 S2 봉합: 표본 미달 캠페인은 지표가 나빠도 REJECT(종국)가 아니라 INCONCLUSIVE다.

    미달 표본 위에서 계산된 지표 verdict는 의미가 없으므로 종국 판정을 만들 수 없다 — 다만 실패
    지표는 context reason으로 함께 남는다.
    """
    spec = AcceptanceSpec.stage_one_default()
    result = evaluate_acceptance(spec, passing_metrics(n_eff=20.0, net_r_lcb=-1.0))
    assert result.disposition is AcceptanceDisposition.INCONCLUSIVE
    assert "n_eff" in result.reasons
    assert "net_r_lcb" in result.reasons
    # reasons ordering: insufficiency leads, failing metrics follow as context.
    assert result.reasons.index("n_eff") < result.reasons.index("net_r_lcb")


def test_negative_expected_shortfall_is_rejected_at_construction() -> None:
    """2026-07-16 검수 S1 봉합: ES는 손실 크기라 음수(-999)가 상한 비교를 그냥 통과하면 안 된다."""
    with pytest.raises(ValueError, match="expected_shortfall_r"):
        passing_metrics(expected_shortfall_r=-999.0)


def test_bool_smuggled_into_numeric_metric_is_rejected() -> None:
    """2026-07-16 검수 S3 봉합: bool/int 무조건 스킵이 열어둔 타입 혼동 구멍을 닫는다."""
    with pytest.raises(ValueError, match="net_r_lcb"):
        passing_metrics(net_r_lcb=True)
    with pytest.raises(ValueError, match="calendar_days"):
        passing_metrics(calendar_days=365.0)
    # NaN smuggled through a float field must still be caught.
    with pytest.raises(ValueError, match="must be finite"):
        passing_metrics(worst_core_cell_net_r_lcb=float("nan"))


def test_sqlite_trial_ledger_holdout_access_survives_restart(tmp_path) -> None:
    """2026-07-16 검수 S2 봉합: holdout 단일접근 가드는 프로세스 재시작을 견뎌야 한다."""
    path = tmp_path / "trials.sqlite3"
    spec = AcceptanceSpec.stage_one_default()
    ledger = SqliteTrialLedger(path)
    campaign = Campaign("campaign-1", spec.digest, "holdout-2026-h2", NOW)
    ledger.register_campaign(campaign)
    ledger.register_campaign(campaign)  # idempotent re-register
    with pytest.raises(RuntimeError, match="campaign id conflict"):
        ledger.register_campaign(Campaign("campaign-1", spec.digest, "holdout-other", NOW))

    trial = TrialRecord("trial-1", "campaign-1", "hypothesis", "code", "data", "config", NOW)
    ledger.append_trial(trial)
    assert ledger.append_trial(trial) == trial
    with pytest.raises(RuntimeError, match="trial id conflict"):
        ledger.append_trial(
            TrialRecord("trial-1", "campaign-1", "changed", "code", "data", "config", NOW)
        )

    access = ledger.open_final_holdout(
        _holdout_trial("trial-holdout", "data-identity-1"),
        requested_at=NOW + timedelta(minutes=1),
        reason="selection complete",
        data_identity="data-identity-1",
    )
    assert access.holdout_id == "holdout-2026-h2"

    # NEW process handle on the same file: the spent holdout stays spent.
    reopened = SqliteTrialLedger(path)
    with pytest.raises(RuntimeError, match="already accessed"):
        reopened.open_final_holdout(
            _holdout_trial("trial-holdout-2", "data-identity-1"),
            requested_at=NOW + timedelta(minutes=2),
            reason="retry after restart",
            data_identity="data-identity-1",
        )


def test_trial_ids_are_append_only_and_every_retry_needs_a_new_id() -> None:
    ledger = InMemoryTrialLedger()
    spec = AcceptanceSpec.stage_one_default()
    ledger.register_campaign(Campaign("campaign-1", spec.digest, "holdout-1", NOW))
    trial = TrialRecord(
        "trial-1",
        "campaign-1",
        "hypothesis",
        "code",
        "data",
        "config",
        NOW,
    )
    ledger.append_trial(trial)
    assert ledger.append_trial(trial) is trial
    with pytest.raises(RuntimeError, match="trial id conflict"):
        ledger.append_trial(
            TrialRecord(
                "trial-1",
                "campaign-1",
                "changed after seeing result",
                "code",
                "data",
                "config",
                NOW,
            )
        )


def test_partial_acceptance_refuses_an_unusable_value_instead_of_reading_it_as_a_pass() -> None:
    """부분 평가도 **생성자와 같은 값 검증**을 통과해야 한다 (2026-09-08 검수 S3 #11).

    구판은 ``AcceptanceMetrics.__post_init__`` 를 우회했으므로 NaN 이 들어오면 모든 비교가
    False 가 되어 그 게이트가 **조용히 통과**했다. 값이 그 축의 값이 될 수 없으면 통과도 탈락도
    아니라 ``metric_invalid:<field>`` 사유의 INCONCLUSIVE 다.
    """
    spec = AcceptanceSpec.stage_one_default()
    consumed = {gate.metric_field for gate in ACCEPTANCE_GATES}
    produced = {"n_eff": float("nan"), "max_drawdown_fraction": 3.0}
    unproduced = sorted(consumed - set(produced))

    result = evaluate_partial_acceptance(spec, produced, unproduced=unproduced)

    assert result.disposition is AcceptanceDisposition.INCONCLUSIVE
    assert "metric_invalid:n_eff" in result.reasons
    assert "metric_invalid:max_drawdown_fraction" in result.reasons
    # 값이 무효인 게이트는 통과로도 탈락으로도 세지 않는다.
    assert "max_drawdown" not in result.reasons
    assert "n_eff" not in result.reasons


def test_partial_acceptance_still_judges_a_valid_value() -> None:
    """무효 값 가드가 정상 값의 판정을 막지 않는다 (게이트 표는 그대로 돈다)."""
    spec = AcceptanceSpec.stage_one_default()
    consumed = {gate.metric_field for gate in ACCEPTANCE_GATES}
    produced = {"max_drawdown_fraction": 0.9}  # 임계 0.15 초과 = 탈락 사유
    unproduced = sorted(consumed - set(produced))

    result = evaluate_partial_acceptance(spec, produced, unproduced=unproduced)

    assert "max_drawdown" in result.reasons
    assert not any(reason.startswith("metric_invalid:") for reason in result.reasons)


def test_a_renamed_campaign_and_holdout_cannot_reopen_the_same_data(tmp_path) -> None:
    """봉인 키는 **데이터 정체**다 — 캠페인 이름도 holdout 이름도 열람 권한을 만들지 못한다.

    구판 키는 ``campaign_id``(+``final_holdout_id``)뿐이라, 새 이름 둘을 붙여 등록하면 이미 열어
    본 그 구간이 미사용으로 돌아갔다(2026-09-08 검수 S1 #4).
    """
    spec = AcceptanceSpec.stage_one_default()
    ledger = SqliteTrialLedger(tmp_path / "trials.sqlite3")
    ledger.register_campaign(Campaign("campaign-1", spec.digest, "holdout-1", NOW))
    ledger.register_campaign(Campaign("campaign-2", spec.digest, "holdout-2", NOW))

    ledger.open_final_holdout(
        _holdout_trial("trial-holdout-1", "same-bytes"),
        requested_at=NOW,
        reason="stage-one final holdout",
        data_identity="same-bytes",
    )

    with pytest.raises(RuntimeError, match="DATA was already accessed"):
        ledger.open_final_holdout(
            _holdout_trial("trial-holdout-2", "same-bytes", campaign="campaign-2"),
            requested_at=NOW + timedelta(minutes=1),
            reason="renamed campaign and renamed holdout",
            data_identity="same-bytes",
        )
    # 다른 데이터는 여전히 열린다 — 봉인은 그 구간에만 걸린다.
    other = ledger.open_final_holdout(
        _holdout_trial("trial-holdout-3", "other-bytes", campaign="campaign-2"),
        requested_at=NOW + timedelta(minutes=2),
        reason="a different window",
        data_identity="other-bytes",
    )
    assert other.data_identity == "other-bytes"


def test_the_data_seal_survives_a_restart(tmp_path) -> None:
    """데이터 봉인도 파일에 남는다 — 새 핸들이 그것을 미사용으로 되돌리지 않는다."""
    spec = AcceptanceSpec.stage_one_default()
    path = tmp_path / "trials.sqlite3"
    ledger = SqliteTrialLedger(path)
    ledger.register_campaign(Campaign("campaign-1", spec.digest, "holdout-1", NOW))
    ledger.register_campaign(Campaign("campaign-2", spec.digest, "holdout-2", NOW))
    ledger.open_final_holdout(
        _holdout_trial("trial-holdout-1", "same-bytes"),
        requested_at=NOW,
        reason="first look",
        data_identity="same-bytes",
    )

    reopened = SqliteTrialLedger(path)
    with pytest.raises(RuntimeError, match="DATA was already accessed"):
        reopened.open_final_holdout(
            _holdout_trial("trial-holdout-2", "same-bytes", campaign="campaign-2"),
            requested_at=NOW + timedelta(minutes=1),
            reason="after restart",
            data_identity="same-bytes",
        )


def test_holdout_access_needs_the_data_identity_it_opens() -> None:
    """무엇을 여는지 말하지 않고 홀드아웃을 열 수 없다(빈 값 = 봉인 없는 열람)."""
    spec = AcceptanceSpec.stage_one_default()
    ledger = InMemoryTrialLedger()
    ledger.register_campaign(Campaign("campaign-1", spec.digest, "holdout-1", NOW))
    with pytest.raises(ValueError, match="data_identity"):
        ledger.open_final_holdout(
            _holdout_trial("trial-holdout", "some-window"),
            requested_at=NOW,
            reason="no data named",
            data_identity="  ",
        )


def test_recording_the_same_trial_again_is_idempotent_across_wall_clocks(tmp_path) -> None:
    """같은 시험의 재기록은 멱등이다 — **벽시계가 다르다는 이유로** 거절하지 않는다.

    계보를 모든 런에 기록하게 되면(스윕·재실행) 같은 (캠페인·가설·code/data/config) 가 다른
    시각에 다시 온다. 그때 죽으면 기록하려는 쪽이 기록을 포기한다. 반대로 **가설이 바뀌면**
    다른 시험이므로 거절해야 한다(결과를 본 뒤 가설을 갈아끼우는 경로).
    """
    ledger = SqliteTrialLedger(tmp_path / "trials.sqlite3")
    spec = AcceptanceSpec.stage_one_default()
    ledger.register_campaign(Campaign("campaign-1", spec.digest, "holdout-1", NOW))
    # 재등록도 시각만 다르면 멱등이다(배치 CLI 가 매 호출마다 등록을 시도한다).
    ledger.register_campaign(
        Campaign("campaign-1", spec.digest, "holdout-1", NOW + timedelta(hours=3))
    )

    trial = TrialRecord("trial-1", "campaign-1", "sweep leg a", "code", "data", "config", NOW)
    ledger.append_trial(trial)
    later = TrialRecord(
        "trial-1", "campaign-1", "sweep leg a", "code", "data", "config",
        NOW + timedelta(days=1),
    )
    stored = ledger.append_trial(later)
    assert stored.created_at == NOW  # 첫 기록 시각이 그 시험이 언제 일어났는지의 사실이다

    with pytest.raises(RuntimeError, match="trial id conflict"):
        ledger.append_trial(
            TrialRecord(
                "trial-1", "campaign-1", "a better story", "code", "data", "config", NOW
            )
        )


def test_data_already_read_by_a_research_trial_cannot_become_the_final_holdout(
    tmp_path,
) -> None:
    """연구 런이 이미 읽은 데이터는 final holdout 이 아니다 (2026-09-08 R2 검수 S1).

    홀드아웃 규율이 지키는 것은 "이 바이트를 판정 전에 본 적이 없다"이다. 열람 봉인
    (``holdout_access``)만 보면 **연구 trial 이 같은 정체성을 이미 열어 본 사실**을 못 본다 —
    그 창으로 후보를 고른 뒤 같은 창을 홀드아웃이라 부르면 승격 판정이 자기가 고른 데이터로
    자기를 채점한다. 두 구현(in-memory·sqlite)이 같은 계약을 쓴다.
    """
    spec = AcceptanceSpec.stage_one_default()
    identity = "content-digest-of-the-window"

    for ledger in (InMemoryTrialLedger(), SqliteTrialLedger(tmp_path / "trials.sqlite3")):
        ledger.register_campaign(Campaign("campaign-1", spec.digest, "holdout-1", NOW))
        ledger.append_trial(
            TrialRecord(
                "trial-1", "campaign-1", "sweep leg a", "code-a", identity, "config", NOW
            )
        )

        with pytest.raises(RuntimeError, match="holdout_already_used_in_research"):
            ledger.open_final_holdout(
                _holdout_trial("trial-holdout", identity),
                requested_at=NOW + timedelta(minutes=1),
                reason="promotion review",
                data_identity=identity,
            )

        # 연구가 만진 적 없는 창은 그대로 열린다(가드가 홀드아웃 자체를 막지 않는다).
        opened = ledger.open_final_holdout(
            _holdout_trial("trial-holdout-2", "an-untouched-window"),
            requested_at=NOW + timedelta(minutes=2),
            reason="promotion review",
            data_identity="an-untouched-window",
        )
        assert opened.data_identity == "an-untouched-window"


def test_the_research_seal_excludes_the_runs_own_row_by_mode_not_by_id(tmp_path) -> None:
    """자기 행 제외는 **모드**로 한다 — trial_id 로 하면 봉인이 통째로 우회된다 (R3 검수 S1).

    trial_id 는 계보(캠페인·데이터·config·code·번들·모드)의 내용 해시라 재실행이 멱등이다.
    모드가 그 키에 없던 구판에서는 연구 런과 나머지 축이 같은 홀드아웃 런이 **같은 id** 를
    받았고, 봉인 쿼리가 "이 런이 방금 쓴 행"을 그 id 로 제외했으므로 연구 행 자체가 제외돼
    연구가 읽은 창이 홀드아웃으로 승인됐다. 여기서는 그 충돌을 **극단으로** 재현한다: 홀드아웃
    런이 연구 행과 **같은 trial_id** 를 들고 와도 열리지 않는다. 두 구현이 같은 계약을 쓴다.
    """
    spec = AcceptanceSpec.stage_one_default()
    researched = "content-digest-of-the-studied-window"
    untouched = "content-digest-of-a-window-nobody-studied"

    for ledger in (InMemoryTrialLedger(), SqliteTrialLedger(tmp_path / "trials.sqlite3")):
        ledger.register_campaign(Campaign("campaign-1", spec.digest, "holdout-1", NOW))
        ledger.append_trial(
            TrialRecord(
                "trial-collision", "campaign-1", "same wording", "code", researched,
                "config", NOW,
            )
        )

        with pytest.raises(RuntimeError, match="holdout_already_used_in_research"):
            ledger.open_final_holdout(
                _holdout_trial("trial-collision", researched),
                requested_at=NOW + timedelta(minutes=1),
                reason="promotion review",
                data_identity=researched,
            )

        # 연구가 만진 적 없는 창은 그대로 열린다(가드가 홀드아웃 자체를 막지 않는다).
        opened = ledger.open_final_holdout(
            _holdout_trial("trial-holdout", untouched),
            requested_at=NOW + timedelta(minutes=2),
            reason="promotion review",
            data_identity=untouched,
        )
        assert opened.data_identity == untouched
        assert opened.trial_id == "trial-holdout"


def test_a_trial_row_written_before_the_mode_column_counts_as_research(tmp_path) -> None:
    """모드 축이 붙기 전의 행은 **연구로 간주**한다 — 마이그레이션이 봉인에 구멍을 내지 않는다.

    옛 파일의 행을 "모드 미상"이라 넘기면 그 창은 아무도 읽지 않은 것이 되어 홀드아웃으로
    열린다. 보수적 기본값(연구)은 봉인이 닫히는 쪽으로 틀린다.
    """
    path = tmp_path / "legacy-trials.sqlite3"
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE trial_campaigns (
                campaign_id TEXT PRIMARY KEY,
                acceptance_spec_digest TEXT NOT NULL,
                final_holdout_id TEXT NOT NULL,
                registered_at TEXT NOT NULL
            );
            CREATE TABLE trial_records (
                trial_id TEXT PRIMARY KEY,
                campaign_id TEXT NOT NULL,
                hypothesis TEXT NOT NULL,
                code_digest TEXT NOT NULL,
                data_digest TEXT NOT NULL,
                config_digest TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        connection.execute(
            "INSERT INTO trial_campaigns VALUES (?, ?, ?, ?)",
            (
                "campaign-1",
                AcceptanceSpec.stage_one_default().digest,
                "holdout-1",
                NOW.isoformat(),
            ),
        )
        connection.execute(
            "INSERT INTO trial_records VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "trial-legacy", "campaign-1", "an old sweep", "code",
                "content-digest-of-the-studied-window", "config", NOW.isoformat(),
            ),
        )
        connection.commit()
    finally:
        connection.close()

    ledger = SqliteTrialLedger(path)
    with pytest.raises(RuntimeError, match="holdout_already_used_in_research"):
        ledger.open_final_holdout(
            _holdout_trial("trial-holdout", "content-digest-of-the-studied-window"),
            requested_at=NOW + timedelta(minutes=1),
            reason="promotion review",
            data_identity="content-digest-of-the-studied-window",
        )


def test_a_final_holdout_row_cannot_be_written_without_opening_the_holdout(tmp_path) -> None:
    """``append_trial`` 은 연구 행만 쌓는다 — 모드 라벨이 열람을 대신할 수 없다 (R4 검수 S1).

    구판은 ``mode=final_holdout`` 행을 원장 API 로 그냥 쓸 수 있었다. 그 행은 봉인 쿼리가 세는
    대상(연구 행)이 아니므로 **실제 열람 0 건인 채로** 같은 데이터의 홀드아웃이 그 뒤에도
    승인됐다 — "이 창을 홀드아웃으로 채점했다"고 계보에 적으면서 아무것도 소모하지 않는
    경로다(Codex R4 반례). 이제 그 행을 만드는 길은 원자 메서드 하나뿐이다.
    """
    spec = AcceptanceSpec.stage_one_default()
    identity = "content-digest-of-the-window"

    for ledger in (InMemoryTrialLedger(), SqliteTrialLedger(tmp_path / "trials.sqlite3")):
        ledger.register_campaign(Campaign("campaign-1", spec.digest, "holdout-1", NOW))

        # (a) 모드 라벨만 붙인 행은 원장이 거절한다.
        with pytest.raises(RuntimeError, match="open_final_holdout"):
            ledger.append_trial(_holdout_trial("trial-fake-1", identity))
        with pytest.raises(RuntimeError, match="open_final_holdout"):
            ledger.append_trial(_holdout_trial("trial-fake-2", identity))

        # (c) Codex 반례: 그런 행 2 건 뒤에도 같은 창의 홀드아웃이 승인되던 경로가 닫혔다 —
        #     행이 안 생기므로 열람은 **처음 여는 것**이고, 그 열람이 캠페인을 봉인한다.
        opened = ledger.open_final_holdout(
            _holdout_trial("trial-holdout", identity),
            requested_at=NOW + timedelta(minutes=1),
            reason="promotion review",
            data_identity=identity,
        )
        assert opened.data_identity == identity
        assert opened.trial_id == "trial-holdout"
        with pytest.raises(RuntimeError, match="sealed"):
            ledger.open_final_holdout(
                _holdout_trial("trial-holdout-2", identity),
                requested_at=NOW + timedelta(minutes=2),
                reason="one more look",
                data_identity=identity,
            )


def test_opening_the_final_holdout_writes_the_access_and_the_row_together(tmp_path) -> None:
    """final_holdout 행 존재 ⇔ 같은 trial_id 의 holdout_access 행 존재 (R4 검수 S1).

    두 삽입이 한 트랜잭션 안에 있으므로 "채점했다는 계보"와 "홀드아웃을 썼다는 사실"이 갈릴 수
    없다. 같은 런의 재실행은 그 결속을 근거로 멱등이고, 다른 정체성으로 다시 여는 것은 봉인에
    걸린다(정체성당 1 회).
    """
    spec = AcceptanceSpec.stage_one_default()
    path = tmp_path / "trials.sqlite3"
    ledger = SqliteTrialLedger(path)
    ledger.register_campaign(Campaign("campaign-1", spec.digest, "holdout-1", NOW))
    trial = _holdout_trial("trial-holdout", "the-untouched-window")

    opened = ledger.open_final_holdout(
        trial,
        requested_at=NOW + timedelta(minutes=1),
        reason="promotion review",
        data_identity="the-untouched-window",
    )
    # 같은 런의 재실행은 멱등이다 — 결속된 열람을 그대로 돌려준다(두 번째 열람이 아니다).
    again = ledger.open_final_holdout(
        trial,
        requested_at=NOW + timedelta(minutes=5),
        reason="promotion review",
        data_identity="the-untouched-window",
    )
    assert again == opened

    connection = sqlite3.connect(path)
    try:
        rows = connection.execute(
            "SELECT trial_id, mode FROM trial_records WHERE mode = ?",
            (TRIAL_MODE_FINAL_HOLDOUT,),
        ).fetchall()
        access = connection.execute(
            "SELECT campaign_id, trial_id, data_identity FROM holdout_access"
        ).fetchall()
    finally:
        connection.close()
    assert [row[0] for row in rows] == ["trial-holdout"]
    assert access == [("campaign-1", "trial-holdout", "the-untouched-window")]

    # 홀드아웃 런은 자기 행에 적힌 창만 연다(라벨과 여는 창이 갈리는 경로를 막는다).
    ledger.register_campaign(Campaign("campaign-2", spec.digest, "holdout-2", NOW))
    with pytest.raises(ValueError, match="data_identity"):
        ledger.open_final_holdout(
            _holdout_trial("trial-mismatch", "row-says-this", campaign="campaign-2"),
            requested_at=NOW + timedelta(minutes=6),
            reason="promotion review",
            data_identity="but-opens-that",
        )
    # 연구 모드 행으로는 열람을 살 수 없다(그 길은 append_trial 이고, 그쪽은 봉인을 닫지 않는다).
    with pytest.raises(ValueError, match="needs a trial row in mode"):
        ledger.open_final_holdout(
            TrialRecord(
                "trial-research-mode", "campaign-2", "promotion review", "code",
                "another-window", "config", NOW,
            ),
            requested_at=NOW + timedelta(minutes=7),
            reason="promotion review",
            data_identity="another-window",
        )

    # 옛 파일이 들고 있을 수 있는 **결속 안 된** final_holdout 행(구판 append_trial 의 산물)은
    # 그 창을 더 열지 못하게 한다 — 그것이야말로 아무것도 소모하지 않고 채점한 런의 흔적이다.
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "INSERT INTO trial_records "
            "(trial_id, campaign_id, hypothesis, code_digest, data_digest, config_digest, "
            "created_at, mode) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "trial-orphan", "campaign-2", "scored, spent nothing", "code",
                "an-orphan-window", "config", NOW.isoformat(), TRIAL_MODE_FINAL_HOLDOUT,
            ),
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(RuntimeError, match="orphan"):
        SqliteTrialLedger(path).open_final_holdout(
            _holdout_trial("trial-holdout-3", "an-orphan-window", campaign="campaign-2"),
            requested_at=NOW + timedelta(minutes=8),
            reason="promotion review",
            data_identity="an-orphan-window",
        )
