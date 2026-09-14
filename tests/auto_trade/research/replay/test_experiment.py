"""A/B 대조 실험 러너의 **전제 계약** — 두 팔이 정말 비교 가능한가.

실제 재생은 여기서 돌리지 않는다(팔 하나가 수십 분이다). 잠그는 것은 러너가 성립시켜야 하는
세 전제와 W_d → Δℓ_d 변환이다: 같은 코드를 A/B 라 부르지 않을 것, 같은 시장경로를 볼 것, 같은
정책 스냅샷을 쓸 것. 셋 중 하나라도 깨지면 그 산출은 비교가 아니라 두 개의 다른 측정이다.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from auto_trade.research.replay import experiment as experiment_module
from auto_trade.research.replay.experiment import (
    ArmResult,
    ExperimentRefused,
    run_experiment,
)


def _arm(
    label: str,
    *,
    source: str,
    returns,
    universe: str = "universe-1",
    config: str = "config-1",
    window: tuple = ("2026-06-01T00:00:00+00:00", "2026-06-05T00:00:00+00:00"),
    planned_total: int = 300,
    scan_errors: int = 0,
) -> ArmResult:
    days = tuple(sorted(returns))
    return ArmResult(
        label=label,
        source_root=f"/tree/{label}",
        run_id=f"replay-{label}",
        runtime_source_digest=source,
        universe_digest=universe,
        config_digest=config,
        evaluation_mode="research_replay",
        log_returns=dict(returns),
        days=days,
        n_days=len(days),
        window_start=window[0],
        window_end=window[1],
        planned_total=planned_total,
        scan_errors=scan_errors,
    )


def _patch_arms(monkeypatch, first: ArmResult, second: ArmResult) -> None:
    produced = iter((first, second))

    def _fake(label, **kwargs):
        return next(produced)

    monkeypatch.setattr(experiment_module, "_run_arm", _fake)
    # 조립 스모크·계보 좌표는 실제 트리를 요구한다 — 이 파일은 러너의 **전제 계약**만 잰다.
    monkeypatch.setattr(
        experiment_module, "assert_arm_assembles", lambda label, **kwargs: ("W1",)
    )
    monkeypatch.setattr(
        experiment_module,
        "manifest_refs",
        lambda datasets: (SimpleNamespace(symbol="BTCUSDT"),),
    )
    monkeypatch.setattr(
        experiment_module, "universe_data_identity", lambda refs: "data-identity-1"
    )
    digests = iter(("code-a", "code-b"))
    monkeypatch.setattr(
        experiment_module, "runtime_source_content_digest", lambda root: next(digests)
    )
    # 계보 행이 적는 config 축 = 두 팔이 쓸 기본 config 의 digest(러너가 미리 계산한다).
    monkeypatch.setattr(
        experiment_module,
        "_normalized_symbol_order",
        lambda config: SimpleNamespace(digest="config-1"),
    )


class _RecordingLedger:
    """append_trial 만 받는 최소 원장 — 러너가 무엇을 기록하는지 그대로 보관한다."""

    def __init__(self) -> None:
        self.trials = []

    def append_trial(self, trial):
        self.trials.append(trial)
        return trial


def _kwargs(tmp_path, ledger=None):
    return dict(
        datasets=["/datasets/btc"],
        arm_a_source=tmp_path / "a",
        arm_b_source=tmp_path / "b",
        runs_root=tmp_path / "runs",
        trial_ledger=ledger if ledger is not None else _RecordingLedger(),
        campaign_id="campaign-ab",
        seed=20260908,
    )


def _series(values):
    return {date(2026, 6, 1 + index): value for index, value in enumerate(values)}


def test_the_same_source_bytes_in_both_arms_is_refused_as_not_an_ab_test(
    tmp_path, monkeypatch
) -> None:
    """같은 코드를 두 번 잰 것을 A/B 라 부르지 않는다 — 대조 실험의 가장 흔한 거짓말."""
    returns = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        _arm("A", source="same-digest", returns=returns),
        _arm("B", source="same-digest", returns=returns),
    )
    with pytest.raises(ExperimentRefused, match="SAME runtime source bytes"):
        run_experiment(**_kwargs(tmp_path))


def test_two_arms_that_read_different_universes_are_refused(tmp_path, monkeypatch) -> None:
    """같은 시장경로가 아니면 Δℓ_d 는 정책 차이가 아니라 데이터 차이를 잰다."""
    returns = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        _arm("A", source="digest-a", returns=returns, universe="universe-1"),
        _arm("B", source="digest-b", returns=returns, universe="universe-2"),
    )
    with pytest.raises(ExperimentRefused, match="same universe"):
        run_experiment(**_kwargs(tmp_path))


def test_two_arms_with_different_configs_are_refused(tmp_path, monkeypatch) -> None:
    """정책 스냅샷이 고정돼야 바뀐 축이 구현 하나로 좁혀진다."""
    returns = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        _arm("A", source="digest-a", returns=returns, config="config-1"),
        _arm("B", source="digest-b", returns=returns, config="config-2"),
    )
    with pytest.raises(ExperimentRefused, match="different runtime configs"):
        run_experiment(**_kwargs(tmp_path))


def test_a_valid_pair_produces_a_paired_block_verdict_over_the_union_of_days(
    tmp_path, monkeypatch
) -> None:
    """전제가 성립하면 두 팔의 **달력일 합집합**에서 Δℓ_d 를 판정한다.

    합집합인 이유: 한 팔에만 있는 날을 버리면 그 날의 사실이 성적표에서 사라진다. 산출기가
    그 날을 ``unpaired_days`` 로 세도록 넘기는 것이 정직하다.
    """
    arm_a = _arm("A", source="digest-a", returns=_series([0.00, 0.00, 0.00, 0.00]))
    arm_b = _arm("B", source="digest-b", returns=_series([0.01, 0.02, 0.03]))
    _patch_arms(monkeypatch, arm_a, arm_b)

    result = run_experiment(**_kwargs(tmp_path))

    assert result.verdict.n_days == 3
    assert result.verdict.unpaired_days == 1  # A 에만 있는 넷째 날
    assert result.verdict.mean_diff == pytest.approx(0.02)
    document = result.as_document()
    assert document["arm_a"]["runtime_source_digest"] == "digest-a"
    assert document["arm_b"]["runtime_source_digest"] == "digest-b"
    # 판정을 만든 증거가 산출물에 남는다 — 없으면 아무도 다시 계산할 수 없다.
    assert document["arm_b"]["log_returns"]["2026-06-02"] == pytest.approx(0.02)
    assert "not a performance claim" in document["note"]


def test_a_bankrupt_day_reaches_the_statistic_as_a_terminal_not_a_number(
    tmp_path, monkeypatch
) -> None:
    """W_d 의 ``terminal: bankrupt`` 는 −∞ 로 넘어가 유한 평균에 섞이지 않는다."""
    arm_a = _arm("A", source="digest-a", returns=_series([0.0, 0.0, 0.0]))
    arm_b = _arm(
        "B", source="digest-b", returns=_series([0.01, float("-inf"), 0.03])
    )
    _patch_arms(monkeypatch, arm_a, arm_b)

    result = run_experiment(**_kwargs(tmp_path))

    assert result.verdict.bankrupt_days == 1
    assert result.verdict.n_days == 2
    assert result.verdict.mean_diff == pytest.approx(0.02)
    assert result.as_document()["arm_b"]["log_returns"]["2026-06-02"] == "-inf"


# ── 2026-09-08 검수 반영: 창 동일성 · 고장 팔 · 계보 필수 ──────────────────────────
def test_two_arms_that_ran_different_windows_are_refused(tmp_path, monkeypatch) -> None:
    """창이 어긋난 두 팔은 비교가 아니다 — ``unpaired_days`` 로 조용히 흡수하지 않는다.

    러너는 digest 3 개만 대조했고 창·좌표는 ``ArmResult`` 에 실리지도 않았다(검수 S2 #8).
    그러면 한 팔이 짧게 돈 실행이 "그 날은 짝이 없었다"로 읽힌다 — 없는 것은 없다고 말해야 한다.
    """
    returns = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        _arm("A", source="digest-a", returns=returns),
        _arm(
            "B",
            source="digest-b",
            returns=returns,
            window=("2026-06-01T00:00:00+00:00", "2026-06-04T00:00:00+00:00"),
        ),
    )
    with pytest.raises(ExperimentRefused, match="different windows"):
        run_experiment(**_kwargs(tmp_path))


def test_two_arms_that_stepped_a_different_grid_are_refused(tmp_path, monkeypatch) -> None:
    """같은 창이라도 좌표 수가 다르면 같은 격자를 밟은 것이 아니다."""
    returns = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        _arm("A", source="digest-a", returns=returns, planned_total=300),
        _arm("B", source="digest-b", returns=returns, planned_total=299),
    )
    with pytest.raises(ExperimentRefused, match="different number of coordinates"):
        run_experiment(**_kwargs(tmp_path))


def test_an_arm_whose_detectors_died_is_refused_not_scored(tmp_path, monkeypatch) -> None:
    """스캔 오류가 있는 팔은 **측정이 아니라 고장**이다 (검수 S1 #6).

    첫 A/B 실행의 A 트리는 되돌리다 만 무기(RF1)가 매 스캔 TypeError 로 죽은 채 결과를 냈고,
    성적표만 보면 그 사실이 "진입이 적었다"로 읽혔다. 러너가 그 결과를 거절해야 한다.
    """
    returns = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        _arm("A", source="digest-a", returns=returns, scan_errors=297),
        _arm("B", source="digest-b", returns=returns),
    )
    with pytest.raises(ExperimentRefused, match="scan errors"):
        run_experiment(**_kwargs(tmp_path))


def test_an_experiment_without_a_ledger_is_refused(tmp_path, monkeypatch) -> None:
    """A/B 는 두 개의 시험이다 — 기록할 곳 없이 돌지 않는다 (검수 S1 #4)."""
    returns = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        _arm("A", source="digest-a", returns=returns),
        _arm("B", source="digest-b", returns=returns),
    )
    kwargs = _kwargs(tmp_path)
    kwargs["trial_ledger"] = None
    with pytest.raises(ExperimentRefused, match="record its lineage"):
        run_experiment(**kwargs)


def test_both_arms_are_recorded_as_trials_before_the_data_opens(tmp_path, monkeypatch) -> None:
    """두 팔이 각각 trial 행이 되고, 그 기록은 **데이터를 열기 전에** 일어난다.

    코드 축은 그 트리의 바이트에서 미리 계산하므로 팔을 돌리지 않아도 기록할 수 있다. 실험은
    최종 홀드아웃을 열지 않는다(원장에 ``open_final_holdout`` 을 부르지 않는다 — 이 스텁
    원장에는 그 메서드 자체가 없다).
    """
    ledger = _RecordingLedger()
    opened = []

    arm_a = _arm("A", source="digest-a", returns=_series([0.00, 0.00, 0.00]))
    arm_b = _arm("B", source="digest-b", returns=_series([0.01, 0.02, 0.03]))
    _patch_arms(monkeypatch, arm_a, arm_b)
    original = experiment_module._run_arm

    def _spy(label, **kwargs):
        opened.append((label, len(ledger.trials)))
        return original(label, **kwargs)

    monkeypatch.setattr(experiment_module, "_run_arm", _spy)

    result = run_experiment(**_kwargs(tmp_path, ledger=ledger))

    # 가설 문장은 팔과 **평가창**을 함께 인용한다(창이 다르면 다른 시험이다 — R2 검수 S1).
    assert [trial.hypothesis for trial in ledger.trials] == [
        "A/B contrast: arm A [step=5m warmup=0 max_ticks=all]",
        "A/B contrast: arm B [step=5m warmup=0 max_ticks=all]",
    ]
    assert {trial.code_digest for trial in ledger.trials} == {"code-a", "code-b"}
    assert {trial.data_digest for trial in ledger.trials} == {"data-identity-1"}
    # 두 팔이 돌기 시작한 시점에 이미 두 trial 이 원장에 있다.
    assert opened == [("A", 2), ("B", 2)]
    assert result.verdict.alternative == "greater"


def test_the_verdict_is_one_sided_and_the_arms_carry_their_window(tmp_path, monkeypatch) -> None:
    """산출물이 판정 좌표(창·좌표 수·스캔 오류·단측 가설)를 스스로 싣는다."""
    returns_a = _series([0.00, 0.00, 0.00])
    returns_b = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        _arm("A", source="digest-a", returns=returns_a),
        _arm("B", source="digest-b", returns=returns_b),
    )

    document = run_experiment(**_kwargs(tmp_path)).as_document()

    assert document["arm_a"]["window_start"] == "2026-06-01T00:00:00+00:00"
    assert document["arm_b"]["planned_total"] == 300
    assert document["arm_a"]["scan_errors"] == 0
    assert document["paired_block"]["alternative"] == "greater"
    # n=3 은 부호검정 해상도(α=0.0125 → 7일) 미만이라 어떤 부호도 판정이 아니다.
    assert document["paired_block"]["verdict"] == "INCONCLUSIVE"
    assert document["paired_block"]["verdict_reason"] == "n_days_below_sign_resolution:3/7"


def test_a_config_the_lineage_row_does_not_name_is_refused(tmp_path, monkeypatch) -> None:
    """계보 행에 적은 정책 스냅샷이 **실제로 돈 그것**이어야 한다.

    두 팔의 trial 은 데이터를 열기 전에 기록되므로 config 축은 러너가 미리 계산한다. 그 값이
    자리표시자가 되지 않도록(0-C) 계산해 적고, 팔이 돌아온 뒤 실제 값과 대조한다 — 어긋나면
    원장이 다른 시험을 가리키는 것이므로 거절한다.
    """
    returns = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        _arm("A", source="digest-a", returns=returns, config="config-actually-other"),
        _arm("B", source="digest-b", returns=returns, config="config-actually-other"),
    )
    with pytest.raises(ExperimentRefused, match="lineage row does not name"):
        run_experiment(**_kwargs(tmp_path))


def test_the_recorded_config_axis_is_not_a_placeholder(tmp_path, monkeypatch) -> None:
    """기록된 config 축은 계산된 digest 이지 "미정" 같은 문자열이 아니다."""
    ledger = _RecordingLedger()
    _patch_arms(
        monkeypatch,
        _arm("A", source="digest-a", returns=_series([0.0, 0.0, 0.0])),
        _arm("B", source="digest-b", returns=_series([0.01, 0.02, 0.03])),
    )

    run_experiment(**_kwargs(tmp_path, ledger=ledger))

    assert {trial.config_digest for trial in ledger.trials} == {"config-1"}


def test_a_different_evaluation_window_is_a_different_trial_row(tmp_path, monkeypatch) -> None:
    """평가창이 다르면 **다른 시험**이다 — 같은 행에 흡수되지 않는다 (2026-09-08 R2 검수 S1).

    구판의 기록 키는 (캠페인·데이터·코드·팔)뿐이라 ``max_ticks`` 300 → 600 으로 창을 바꿔
    몇 번을 다시 돌려도 원장에는 2 행만 남았다 — 멱등 dedupe 가 **반복 시험을 숨겨** 다중 시험
    보정(DSR)의 분모를 훼손한다. 같은 창의 재실행은 여전히 멱등이어야 한다(같은 시험이다).
    """
    ledger = _RecordingLedger()

    def _run(**overrides):
        _patch_arms(
            monkeypatch,
            _arm("A", source="digest-a", returns=_series([0.00, 0.00, 0.00])),
            _arm("B", source="digest-b", returns=_series([0.01, 0.02, 0.03])),
        )
        before = len(ledger.trials)
        run_experiment(**{**_kwargs(tmp_path, ledger=ledger), **overrides})
        return [trial.trial_id for trial in ledger.trials[before:]]

    short = _run(max_ticks=300)
    long_window = _run(max_ticks=600)
    warmed = _run(max_ticks=300, warmup_ticks=6048)
    repeat = _run(max_ticks=300)

    assert len(short) == 2
    assert repeat == short  # 같은 창의 재실행 = 같은 시험(멱등)
    assert not set(short) & set(long_window)  # 창이 다르면 새 행
    assert not set(short) & set(warmed)  # warmup 도 평가창의 축이다
    # 행 자체가 어떤 창을 돈 것인지 말한다(불투명한 중복 행이 아니다).
    assert all("max_ticks=300" in trial.hypothesis for trial in ledger.trials[:2])
    assert all("max_ticks=600" in trial.hypothesis for trial in ledger.trials[2:4])


# ── 팔의 두 번째 축 = 번들 (S09 §4 갭 1·2) ──────────────────────────────────────
_BASE_BUNDLE = {
    "bundle_id": "l3-base",
    "strategy_id": "L3_trendline_bounce_day",
    "parameter_overrides": {},
    "force_state": "active",
}
_RELAXED_BUNDLE = {
    "bundle_id": "l3-volume-relax5",
    "strategy_id": "L3_trendline_bounce_day",
    "parameter_overrides": {"trendline_volume_ratio": 1.14},
    "force_state": "active",
}


def _bundle_digest(document) -> str:
    from auto_trade.research.replay.bundle import bundle_from_document

    return bundle_from_document(document).digest


def test_the_same_tree_with_two_different_bundles_is_a_valid_ab_contrast(
    tmp_path, monkeypatch
) -> None:
    """같은 소스 트리 + 다른 번들 = 정당한 A/B (다이얼 완화 대조의 유일한 경로).

    종전 러너는 팔의 축이 소스 트리 하나뿐이라 이 대조를 **구조적으로** 거절했다.
    """
    returns = _series([0.01, 0.02, 0.03])
    arm_a = ArmResult(
        **{
            **_arm("A", source="same-tree", returns=returns).__dict__,
            "bundle_id": "l3-base",
            "bundle_digest": _bundle_digest(_BASE_BUNDLE),
        }
    )
    arm_b = ArmResult(
        **{
            **_arm("B", source="same-tree", returns=returns).__dict__,
            "bundle_id": "l3-volume-relax5",
            "bundle_digest": _bundle_digest(_RELAXED_BUNDLE),
        }
    )
    _patch_arms(monkeypatch, arm_a, arm_b)
    ledger = _RecordingLedger()

    result = run_experiment(
        **_kwargs(tmp_path, ledger),
        arm_a_bundle=_BASE_BUNDLE,
        arm_b_bundle=_RELAXED_BUNDLE,
    )

    assert result.arm_a.bundle_digest != result.arm_b.bundle_digest
    document = result.as_document()
    assert document["arm_b"]["bundle_id"] == "l3-volume-relax5"
    # 계보: 두 팔이 서로 다른 trial 행이고, 번들 축이 키에 들어간다.
    assert len({trial.trial_id for trial in ledger.trials}) == 2
    assert all("bundle=" in trial.hypothesis for trial in ledger.trials)


def test_the_same_tree_with_the_same_bundle_is_still_refused(tmp_path, monkeypatch) -> None:
    """번들 축이 생겨도 "소스도 번들도 같음"은 여전히 하나를 두 번 잰 것이다."""
    returns = _series([0.01, 0.02, 0.03])
    same = {
        "bundle_id": "l3-base",
        "bundle_digest": _bundle_digest(_BASE_BUNDLE),
    }
    _patch_arms(
        monkeypatch,
        ArmResult(**{**_arm("A", source="same-tree", returns=returns).__dict__, **same}),
        ArmResult(**{**_arm("B", source="same-tree", returns=returns).__dict__, **same}),
    )

    with pytest.raises(ExperimentRefused, match="same bundle"):
        run_experiment(
            **_kwargs(tmp_path),
            arm_a_bundle=_BASE_BUNDLE,
            arm_b_bundle=dict(_BASE_BUNDLE),
        )


def test_an_arm_that_ran_a_bundle_the_lineage_does_not_name_is_refused(
    tmp_path, monkeypatch
) -> None:
    """계보 행에 적은 번들 축이 실제로 돈 그것이어야 한다 (config 축과 같은 계약)."""
    returns = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        ArmResult(
            **{
                **_arm("A", source="tree-a", returns=returns).__dict__,
                "bundle_digest": "a-digest-that-was-never-declared",
            }
        ),
        ArmResult(
            **{
                **_arm("B", source="tree-b", returns=returns).__dict__,
                "bundle_digest": _bundle_digest(_RELAXED_BUNDLE),
            }
        ),
    )

    with pytest.raises(ExperimentRefused, match="lineage row does not name"):
        run_experiment(
            **_kwargs(tmp_path),
            arm_a_bundle=_BASE_BUNDLE,
            arm_b_bundle=_RELAXED_BUNDLE,
        )


def test_a_malformed_bundle_document_is_refused_before_any_arm_runs(
    tmp_path, monkeypatch
) -> None:
    """오타난 번들은 몇 시간짜리 런 뒤가 아니라 **시작 전에** 죽는다."""
    from auto_trade.research.replay.bundle import BundleDocumentError

    returns = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        _arm("A", source="tree-a", returns=returns),
        _arm("B", source="tree-b", returns=returns),
    )

    with pytest.raises(BundleDocumentError):
        run_experiment(
            **_kwargs(tmp_path),
            arm_a_bundle=_BASE_BUNDLE,
            arm_b_bundle={**_RELAXED_BUNDLE, "unknown_key": 1},
        )


def test_the_arm_script_hands_the_bundle_to_the_existing_run_replay_argument() -> None:
    """드라이버 시그니처는 손대지 않는다 — 자식이 기존 ``bundle`` 인자를 구성한다."""
    script = experiment_module._arm_script()

    assert "from auto_trade.research.replay.bundle import bundle_from_document" in script
    assert "bundle = None if document is None else bundle_from_document(document)" in script
    assert "    bundle=bundle,\n" in script


def test_the_assembly_smoke_assembles_the_arms_own_bundle() -> None:
    """번들 축이 있으면 조립 스모크가 **그 번들의 조립**을 확인한다(범위 밖 다이얼 조기 거절)."""
    smoke = experiment_module._ASSEMBLY_SMOKE

    assert "strategy_ids=(bundle.strategy_id,)" in smoke
    assert "parameter_overrides=bundle.parameter_overrides" in smoke
    assert "force_state=bundle.force_state" in smoke


def test_the_cli_reads_a_bundle_file_or_declares_no_axis(tmp_path) -> None:
    import json

    path = tmp_path / "bundle.json"
    path.write_text(json.dumps(_RELAXED_BUNDLE), encoding="utf-8")

    assert experiment_module._bundle_document(None) is None
    assert experiment_module._bundle_document(str(path)) == _RELAXED_BUNDLE


# ── 동일성은 라벨이 아니라 거동 축으로 (opus 검수 S2, 2026-09-09) ─────────────────
def test_a_bundle_that_only_renames_the_same_behaviour_is_not_a_second_arm(
    tmp_path, monkeypatch
) -> None:
    """이름만 다른 두 번들은 A/B 가 아니다 — Δℓ≡0 성적표를 정당한 대조로 통과시키지 않는다.

    ``bundle_id`` 는 identity 축(런 저장소를 가르는 라벨)이라 ``digest`` 에는 남아야 하지만,
    "두 팔이 실제로 다른 것을 재는가"는 **거동 축**(전략·오버라이드·강제 상태·매뉴얼)의 질문이다.
    """
    relabelled = {**_BASE_BUNDLE, "bundle_id": "l3-base-copy", "notes": "이름만 다르다"}
    assert _bundle_digest(_BASE_BUNDLE) != _bundle_digest(relabelled)  # 라벨은 identity 축

    returns = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        ArmResult(
            **{
                **_arm("A", source="same-tree", returns=returns).__dict__,
                "bundle_id": "l3-base",
                "bundle_digest": _bundle_digest(_BASE_BUNDLE),
            }
        ),
        ArmResult(
            **{
                **_arm("B", source="same-tree", returns=returns).__dict__,
                "bundle_id": "l3-base-copy",
                "bundle_digest": _bundle_digest(relabelled),
            }
        ),
    )

    with pytest.raises(ExperimentRefused, match="same bundle"):
        run_experiment(
            **_kwargs(tmp_path),
            arm_a_bundle=_BASE_BUNDLE,
            arm_b_bundle=relabelled,
        )


def test_the_behaviour_digest_ignores_the_label_but_not_the_dials() -> None:
    """거동 축 digest 의 계약: 라벨·메모는 빼고 전략·오버라이드·강제 상태·매뉴얼은 넣는다."""
    from auto_trade.research.replay.bundle import bundle_from_document

    base = bundle_from_document(_BASE_BUNDLE)
    relabelled = bundle_from_document(
        {**_BASE_BUNDLE, "bundle_id": "another-name", "notes": "메모"}
    )
    relaxed = bundle_from_document(_RELAXED_BUNDLE)
    restated = bundle_from_document({**_BASE_BUNDLE, "force_state": "passive_observe"})

    assert base.behavior_digest == relabelled.behavior_digest
    assert base.digest != relabelled.digest  # identity 는 여전히 라벨을 센다
    assert base.behavior_digest != relaxed.behavior_digest
    assert base.behavior_digest != restated.behavior_digest


def test_the_trial_row_keys_on_the_behaviour_axis_not_the_label(
    tmp_path, monkeypatch
) -> None:
    """계보 trial 키의 번들 축 = 거동 digest — 이름만 바꾼 반복 시험이 새 행으로 늘지 않는다."""
    from auto_trade.research.replay.bundle import bundle_from_document

    returns = _series([0.01, 0.02, 0.03])
    _patch_arms(
        monkeypatch,
        ArmResult(
            **{
                **_arm("A", source="tree-a", returns=returns).__dict__,
                "bundle_digest": _bundle_digest(_BASE_BUNDLE),
            }
        ),
        ArmResult(
            **{
                **_arm("B", source="tree-b", returns=returns).__dict__,
                "bundle_digest": _bundle_digest(_RELAXED_BUNDLE),
            }
        ),
    )
    ledger = _RecordingLedger()

    run_experiment(
        **_kwargs(tmp_path, ledger),
        arm_a_bundle=_BASE_BUNDLE,
        arm_b_bundle=_RELAXED_BUNDLE,
    )

    behaviour = bundle_from_document(_BASE_BUNDLE).behavior_digest
    assert any(behaviour[:12] in trial.hypothesis for trial in ledger.trials)


@pytest.mark.parametrize("bankrupt", [False, True])
def test_daily_producer_through_experiment_json_preserves_paired_inputs(tmp_path, bankrupt):
    import json
    from datetime import datetime, timedelta, timezone
    from auto_trade.research.replay.report import FundingSettlement, reconstruct_daily_equity

    start = datetime(2026, 6, 1, 15, tzinfo=timezone.utc)
    end = start + timedelta(days=30)
    curves = []
    arms = []
    raw = []
    for label in ("A", "B"):
        settlements = []
        if label == "B":
            for i in range(30):
                at = start + timedelta(days=i, hours=12)
                amount = -20_000.0 if bankrupt and i == 29 else (i % 4 + 1) * 1e-7
                settlements.append(FundingSettlement("p", at, at, at, amount))
        curve = reconstruct_daily_equity(
            fills=[], settlements=settlements, marks={}, seed_equity=10_000.0,
            window_start=start - timedelta(milliseconds=1), window_end=end,
        )
        curves.append(curve)
        values = {date.fromisoformat(p.day): float("-inf") if p.terminal == "bankrupt"
                  else p.log_return for p in curve.days}
        raw.append(values)
        payload = {"report": {
            "run_id": label, "runtime_source_digest": label, "config_digest": "same",
            "dataset": {"digest": "same", "window_start": start.isoformat(),
                        "window_end": end.isoformat()},
            "review": {"evaluation_mode": "research_replay"},
            "time_axis": {"planned_total": 30}, "funnel": {"scan_errors": 0},
        }, "daily_equity": curve.as_document()}
        arm = experiment_module._arm_result(
            label, tmp_path, json.loads(json.dumps(payload, allow_nan=False)))
        assert arm.log_returns == values  # exact floats, not approximate financial values
        arms.append(arm)

    options = {"days": sorted(raw[0]), "seed": 17, "resamples": 499}
    paired = experiment_module.paired_block_bootstrap
    expected = paired(*raw, **options)
    actual = paired(arms[0].log_returns, arms[1].log_returns, **options)
    assert actual == expected
    result = experiment_module.ExperimentResult(*arms, actual, experiment_module.RESULT_NOTE)
    document = json.loads(result.to_json())
    restored = [{date.fromisoformat(day): float(value)
                 for day, value in document[key]["log_returns"].items()}
                for key in ("arm_a", "arm_b")]
    assert restored == raw
    assert paired(*restored, **options) == expected
    assert document["paired_block"] == expected.as_document()
    if bankrupt:
        assert document["arm_b"]["log_returns"][curves[1].days[-1].day] == "-inf"
    else:
        rounded = {day: round(value, 10) for day, value in raw[1].items()}
        assert paired(raw[0], rounded, **options).mean_diff != expected.mean_diff
    # Tiny synthetic differences test precision, not economic significance.


def test_arm_document_preserves_direct_finite_values_and_terminal():
    import json
    values = _series([1e-11, -4e-11, 0.12345678901234568, float("-inf")])
    arm = _arm("B", source="b", returns=values)
    saved = json.loads(json.dumps(arm.as_document(), allow_nan=False))
    assert {date.fromisoformat(day): float(value)
            for day, value in saved["log_returns"].items()} == values
    assert list(saved["log_returns"].values())[-1] == "-inf"


def test_an_arm_report_without_a_bundle_block_is_read_as_no_axis_not_refused(
    tmp_path,
) -> None:
    """옛 판 리포트(번들 블록 없음)를 팔로 써도 완주 뒤 거절되지 않는다 — 축 없음 = ``""``."""
    payload = {
        "report": {
            "run_id": "replay-old",
            "runtime_source_digest": "code-old",
            "config_digest": "config-1",
            "dataset": {
                "digest": "universe-1",
                "window_start": "2026-06-01T00:00:00+00:00",
                "window_end": "2026-06-05T00:00:00+00:00",
            },
            "review": {"evaluation_mode": "research_replay"},
            "time_axis": {"planned_total": 300},
            "funnel": {"scan_errors": 0},
        },
        "daily_equity": {"days": [{"day": "2026-06-01", "log_return": 0.01}]},
    }

    result = experiment_module._arm_result("A", tmp_path / "a", payload)

    assert (result.bundle_id, result.bundle_digest) == ("", "")
    assert result.n_days == 1
