from __future__ import annotations

import json
import logging
import sqlite3
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from auto_trade.position.models import ManageMode
from auto_trade.position.playbook import (
    ManagementPlaybook,
    PlaybookAction,
    PlaybookStep,
)
from auto_trade.research.replay import batch
from auto_trade.research.replay import driver as driver_module
from auto_trade.research.replay import report as report_module
from auto_trade.research.learn.acceptance import AcceptanceSpec
from auto_trade.research.learn.trials import Campaign, SqliteTrialLedger
from auto_trade.research.replay.dataset import DatasetManifest
from auto_trade.research.replay.driver import ReplayStoreExists
from tests.auto_trade.research.replay.test_driver import SYMBOL, _BUNDLE_WEAPON, build_dataset

#: 번들이 선언한 매뉴얼의 대역 — baseline(스텝 0)과 구분되는 실물 스텝 1개.
_SUPPLIED_MANUAL = ManagementPlaybook(
    playbook_id="supplied-manual-v1",
    steps=(PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),),
)


#: 패치 이전의 진짜 함수 — 한 테스트에서 두 번 감쌀 때 스파이가 스파이를 감싸지 않게 한다.
_REAL_RUN_REPLAY = batch.run_replay
_REAL_BUILD_RUNTIME = driver_module.build_runtime


def _short_runs(monkeypatch, *, ticks: int = 2) -> dict:
    """배치가 부르는 real ``run_replay`` 를 짧은 창으로만 돌린다(엔진은 진짜, 창만 2틱).

    ``max_ticks`` 는 배치의 공개 인자가 아니다 — 테스트를 위해 프로덕션 API 를 넓히는 대신
    호출 지점을 감싼다. 조립·판정·매뉴얼 주입은 전부 실제 경로 그대로 실행된다.
    """
    captured: dict = {}
    real_run_replay = _REAL_RUN_REPLAY
    real_build_runtime = _REAL_BUILD_RUNTIME

    def _spy_build_runtime(*args, **kwargs):
        runtime = real_build_runtime(*args, **kwargs)
        captured["runtime"] = runtime
        return runtime

    def _short_replay(dataset_dir, **kwargs):
        kwargs.setdefault("max_ticks", ticks)
        return real_run_replay(dataset_dir, **kwargs)

    monkeypatch.setattr(driver_module, "build_runtime", _spy_build_runtime)
    monkeypatch.setattr(batch, "run_replay", _short_replay)
    return captured


def _injected_playbook(captured: dict) -> ManagementPlaybook:
    """이 런의 08 관리 레인이 실제로 들고 있는 매뉴얼(플래그가 아니라 실물)."""
    return captured["runtime"].ticks._manage_pipeline._playbook


def _manage_mode(captured: dict) -> ManageMode:
    """이 런의 08 관리 레인이 실제로 판정에 쓰는 채점 권한(라벨이 아니라 실물)."""
    return captured["runtime"].ticks._manage_pipeline._manage_mode


def _lineage(tmp_path: Path, campaign: str = "campaign-batch"):
    """이 배치의 계보 원장 — 스윕은 계보 없이 돌 수 없다(검수 S2 #7)."""
    ledger = SqliteTrialLedger(tmp_path / "trials.sqlite3")
    ledger.register_campaign(
        Campaign(
            campaign_id=campaign,
            acceptance_spec_digest=AcceptanceSpec.stage_one_default().digest,
            final_holdout_id=f"holdout-{campaign}",
            registered_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
    )
    return {"trial_ledger": ledger, "campaign_id": campaign}


def _write_manifest(directory: Path, dataset_id: str, *, symbol: str = "BTCUSDT") -> str:
    """최소지만 **유효한** manifest 를 쓰고 그 digest 를 돌려준다(기록 digest = 재계산 값)."""
    manifest = DatasetManifest(
        dataset_id=dataset_id,
        symbol=symbol,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 2),
        intervals=("5m",),
        files=(),
        source_base_url="https://data.binance.vision",
    )
    (directory / "manifest.json").write_text(
        json.dumps(
            manifest.as_document(built_at=datetime(2026, 1, 3, tzinfo=timezone.utc)),
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return manifest.digest


def test_existing_report_reuse_does_not_parse_platform_path_separators(
    tmp_path: Path, monkeypatch
) -> None:
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    # manifest 는 **읽히는 실물**이어야 한다: 계보 게이트가 문서를 재계산·대조하므로
    # (``universe.manifest_refs`` → ``DatasetManifest.from_document``) 반쪽 문서는 거절된다.
    _write_manifest(dataset, "dataset-1")
    runs = tmp_path / "runs"
    existing = runs / "replay-windows-path"
    existing.mkdir(parents=True)
    (existing / "report.json").write_text(
        json.dumps(
            {
                "run_id": existing.name,
                # 재사용은 **같은 판**일 때만 허용된다(아래 전용 테스트) — 이 픽스처는 경로 파싱을
                # 재므로 현재 판을 명시해 그 게이트를 통과시킨다.
                "report_version": driver_module.REPORT_VERSION,
                "runtime_source_digest": driver_module.runtime_source_content_digest(),
                "manage_mode": driver_module.DEFAULT_REPLAY_MANAGE_MODE.value,
                "dataset": {"digest": "d" * 64},
                "bundle": {"effect": "strategy_filter"},
                "fidelity": {},
                "funnel": {"scan_candidates": 1, "entry_fills": 0},
                "economics": {"closes": 0, "seed_equity": 10000.0},
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(batch, "_scoring_bundle", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(
        batch,
        "run_replay",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ReplayStoreExists(existing)),
    )
    monkeypatch.setattr(batch, "build_quant_report", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(batch, "_strategy_source_snapshot", lambda *_args, **_kwargs: None)

    output = batch.run_batch(
        dataset,
        strategy_ids=["strategy-a"],
        runs_root=runs,
        batches_root=tmp_path / "batches",
        **_lineage(tmp_path),
    )
    row = json.loads(output.read_text(encoding="utf-8"))["rows"][0]

    assert row["run_id"] == existing.name
    assert row["reused"] is True
    assert "error" not in row
    # 재사용 행도 무엇이 채점했는지 말한다(run_id 가 매뉴얼 digest 를 먹으므로 재사용 런은
    # 반드시 같은 매뉴얼의 런이다 — 그 사실을 성적표가 스스로 적는다).
    assert row["playbook_id"] == batch.BASELINE_SCORING_PLAYBOOK.playbook_id
    assert row["playbook_source"] == "baseline"


# ── 채점 매뉴얼 정렬 (A4 / B4) ────────────────────────────────────────────────────
def test_the_baseline_manual_reaches_the_manage_lane_of_every_scored_run(
    tmp_path, monkeypatch
) -> None:
    """매뉴얼 없는 전략은 **선언된 baseline** 으로 채점된다 — 08 레인이 그 실물을 들고 돈다.

    필드가 적혔는지가 아니라 관리 레인이 실제로 그 객체를 받았는지를 본다(적히기만 하고
    주입되지 않으면 성적표는 있지도 않은 관리자를 채점했다고 말하게 된다 — §3-O).
    baseline 은 스텝 0 이라 청산 좌표를 도면에 남긴다: 그 사실이 ``bundle.effect`` 에 관리
    축이 적히지 않는 것으로 확인된다("반영된 척" 금지).
    """
    captured = _short_runs(monkeypatch)
    dataset_dir = build_dataset(tmp_path)
    output = batch.run_batch(
        dataset_dir,
        strategy_ids=[_BUNDLE_WEAPON],
        runs_root=tmp_path / "runs",
        batches_root=tmp_path / "batches",
        **_lineage(tmp_path),
    )

    assert _injected_playbook(captured) is batch.BASELINE_SCORING_PLAYBOOK

    document = json.loads(output.read_text(encoding="utf-8"))
    row = document["rows"][0]
    assert "error" not in row
    assert document["batch_version"] == 9
    # 판 9 (S04): 헤더가 유니버스를 싣는다 — 데이터셋 하나짜리 배치는 종전 좌표 그대로다
    # (기존 소비자·파일명 무손상), ``datasets``/``symbols`` 가 실제 재생 대상을 말한다.
    assert document["universe_id"] == document["dataset_id"]
    assert [item["symbol"] for item in document["datasets"]] == [SYMBOL]
    assert document["symbols"] == [SYMBOL]
    assert document["symbol"] == SYMBOL
    assert output.name.startswith(document["universe_id"])
    # ``dataset_digest`` 는 **manifest digest 그대로**여야 한다(2026-09-08 검수 S2 #5): 운영
    # 파이프라인이 산출을 입력 manifest 와 대조해 다르면 throw 하고
    # (``scripts/replay/run_batch_pipeline.ps1``), 데스크가 같은 키로 두 성적표의 데이터셋
    # 동일성을 본다. 유니버스 digest 는 별도 키다 — 값의 의미를 조용히 바꾸지 않는다.
    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    assert document["dataset_digest"] == manifest["digest"]
    assert document["universe_digest"] != manifest["digest"]  # 축이 둘이라는 사실 자체를 잠근다
    assert document["dataset_id"] == manifest["dataset_id"]
    # 판 7 (대표님 (b) 2026-09-03): 배치 기본 채점 권한 = LATTICE(라이브 거울),
    # 그리고 행은 **런 자신이 말한 값**을 싣는다.
    assert document["manage_mode"] == "lattice"
    assert row["manage_mode"] == "lattice"
    # 판 6 (CR-4 MAJOR-2/3): 억제 크기 + 실현-전용 낙폭 키가 행에 실린다(리포트 값 그대로).
    assert isinstance(row["manage_suppressed_by_action"], dict)
    assert "max_realized_drawdown_fraction" in row
    assert "max_drawdown_fraction" not in row
    assert "add_fills" in row
    assert _manage_mode(captured) is ManageMode.LATTICE
    assert document["baseline_playbook"] == {
        "playbook_id": "hold_to_scenario_v1",
        "digest": batch.BASELINE_SCORING_PLAYBOOK.digest,
        "steps": [],
    }
    assert row["playbook_id"] == "hold_to_scenario_v1"
    assert row["playbook_digest"] == batch.BASELINE_SCORING_PLAYBOOK.digest
    assert row["playbook_steps"] == []
    assert row["playbook_source"] == "baseline"
    assert row["bundle_effect"] == "strategy_filter"

    report = json.loads(
        (tmp_path / "runs" / row["run_id"] / "report.json").read_text(encoding="utf-8")
    )
    # 런 자신의 성적표도 같은 매뉴얼을 가리킨다(배치 JSON 과 런 store 가 갈라지지 않는다).
    assert report["bundle"]["bundle_id"].endswith("@hold_to_scenario_v1")


def test_a_two_dataset_batch_scores_one_universe(tmp_path, monkeypatch) -> None:
    """배치도 유니버스 단위로 채점한다 (S04) — 심볼별 파일 2개가 아니라 성적표 1개다.

    파일명·헤더가 유니버스 좌표를 쓰고 ``datasets``/``symbols`` 가 실제 재생 대상을 싣는다.
    창은 데이터셋 창의 교집합(시작 최댓값 ~ 종료 최솟값)이라 드라이버 시간축과 같은 말을 한다.
    """
    _short_runs(monkeypatch)
    btc = build_dataset(tmp_path / "btc")
    eth = build_dataset(
        tmp_path / "eth",
        symbol="ETHUSDT",
        start_date=date(2026, 6, 2),
        end_date=date(2026, 6, 3),
    )

    output = batch.run_batch(
        [btc, eth],
        strategy_ids=[_BUNDLE_WEAPON],
        runs_root=tmp_path / "runs",
        batches_root=tmp_path / "batches",
        **_lineage(tmp_path),
    )
    document = json.loads(output.read_text(encoding="utf-8"))

    assert document["symbols"] == ["BTCUSDT", "ETHUSDT"]
    assert document["symbol"] == "BTCUSDT+ETHUSDT"
    assert [item["symbol"] for item in document["datasets"]] == ["BTCUSDT", "ETHUSDT"]
    assert document["universe_id"].startswith("BTCUSDT+ETHUSDT_")
    assert output.name == f"{document['universe_id']}__5m.json"
    # 교집합 창 = 두 데이터셋이 함께 덮는 구간뿐이다(없는 날을 다른 심볼로 채우지 않는다).
    assert document["window"] == {"start": "2026-06-02", "end": "2026-06-02"}
    assert document["rows"][0].get("error") is None

    report = json.loads(
        (tmp_path / "runs" / document["rows"][0]["run_id"] / "report.json").read_text(
            encoding="utf-8"
        )
    )
    # 배치 헤더와 런 성적표가 같은 유니버스를 가리킨다(두 좌표가 갈라지면 소비자가 오독한다).
    assert report["dataset"]["dataset_id"] == document["universe_id"]
    assert report["dataset"]["digest"] == document["universe_digest"]
    assert report["dataset"]["symbols"] == ["BTCUSDT", "ETHUSDT"]
    # ``dataset_digest`` 는 **단일 manifest 대조용 키**다(운영 파이프라인·데스크가 그렇게 읽는다).
    # 여러 데이터셋 유니버스에는 대조할 manifest 가 없으므로 비운다 — 유니버스 digest 를 그
    # 자리에 넣어 소비자가 manifest 와 대조하다 throw 하게 만들지 않는다.
    assert document["dataset_digest"] == ""

    history = (
        tmp_path / "strategy_history" / f"{_BUNDLE_WEAPON}.jsonl"
    ).read_text(encoding="utf-8")
    assert json.loads(history.splitlines()[0])["universe_id"] == document["universe_id"]


def test_a_supplied_manual_wins_over_the_baseline_and_is_a_different_run(
    tmp_path, monkeypatch
) -> None:
    """번들이 매뉴얼을 선언하면 그것이 채점한다 — baseline 은 '없을 때'의 값이다.

    같은 전략·같은 창인데 run_id 가 다르다는 것이 매뉴얼이 런 identity 안에 있다는 증거다
    (두 성적표를 나중에 나란히 놓고 비교할 수 있는 근거).
    """
    dataset = build_dataset(tmp_path)

    baseline_captured = _short_runs(monkeypatch)
    baseline_output = batch.run_batch(
        dataset,
        strategy_ids=[_BUNDLE_WEAPON],
        runs_root=tmp_path / "runs",
        batches_root=tmp_path / "batches-baseline",
        **_lineage(tmp_path),
    )
    assert _injected_playbook(baseline_captured) is batch.BASELINE_SCORING_PLAYBOOK

    supplied_captured = _short_runs(monkeypatch)
    supplied_output = batch.run_batch(
        dataset,
        strategy_ids=[_BUNDLE_WEAPON],
        playbooks={_BUNDLE_WEAPON: _SUPPLIED_MANUAL},
        runs_root=tmp_path / "runs",
        batches_root=tmp_path / "batches-supplied",
        **_lineage(tmp_path),
    )
    assert _injected_playbook(supplied_captured) is _SUPPLIED_MANUAL

    baseline_row = json.loads(baseline_output.read_text(encoding="utf-8"))["rows"][0]
    supplied_row = json.loads(supplied_output.read_text(encoding="utf-8"))["rows"][0]
    assert supplied_row["playbook_id"] == "supplied-manual-v1"
    assert supplied_row["playbook_source"] == "supplied"
    assert supplied_row["playbook_steps"] == [
        {"trigger_r": 1.0, "action": "partial_exit", "fraction": 0.3, "stop_to_r": 0.0}
    ]
    assert supplied_row["bundle_effect"] == "strategy_filter+playbook"
    assert supplied_row["run_id"] != baseline_row["run_id"]

    # 변천사 원장도 두 측정을 각각 보존한다(매뉴얼이 중복 판정 키 안에 있다).
    ledger = (tmp_path / "strategy_history" / f"{_BUNDLE_WEAPON}.jsonl").read_text(
        encoding="utf-8"
    )
    digests = {json.loads(line)["playbook_digest"] for line in ledger.splitlines()}
    assert digests == {batch.BASELINE_SCORING_PLAYBOOK.digest, _SUPPLIED_MANUAL.digest}


def test_every_row_carries_the_declared_holdout_split(tmp_path, monkeypatch) -> None:
    """행·헤더가 과적합 가드 축을 싣는다 — 5년 단일 창 성적을 홀드아웃 없이 읽지 않게.

    헤더 = 이 배치가 쓴 분할 좌표(선언), 행 = 그 좌표로 성적표가 실제로 계산한 값
    (``manage_mode`` 와 같은 선언/실측 짝).
    """
    _short_runs(monkeypatch)
    output = batch.run_batch(
        build_dataset(tmp_path),
        strategy_ids=[_BUNDLE_WEAPON],
        runs_root=tmp_path / "runs",
        batches_root=tmp_path / "batches",
        **_lineage(tmp_path),
    )
    document = json.loads(output.read_text(encoding="utf-8"))
    row = document["rows"][0]

    assert document["holdout_split"] == {
        "fraction": report_module.OOS_HOLDOUT_FRACTION,
        "attribution": report_module.SPLIT_ATTRIBUTION,
        "minimum_cohort_trades": report_module.SMALL_SAMPLE_MINIMUM,
    }
    assert row["split_available"] is True
    # 데이터셋 창(2일)의 마지막 20% — 배치가 다시 자르지 않고 성적표 값을 그대로 옮긴다.
    quant = report_module.build_quant_report(
        tmp_path / "runs" / row["run_id"],
        seed_capital=10_000.0,
        dataset_meta=json.loads(
            (tmp_path / "runs" / row["run_id"] / "report.json").read_text(encoding="utf-8")
        )["dataset"],
        fidelity={"execution": "MODELED"},
    )
    assert row["split_boundary_at"] == quant.split.boundary_at.isoformat()
    # 리플레이 드라이버 틱 목록에 캘리브레이션 레인이 없으므로 학습은 얼어 있다(실측 프로브).
    assert row["split_learning_state"] == report_module.LEARNING_STATE_FROZEN
    # 이 스모크 창은 체결이 없다 — 그 사실이 0 과 라벨로 정직하게 실린다(빈칸 아님).
    assert (row["split_is_closes"], row["split_oos_closes"]) == (0, 0)
    assert row["split_consistency"] == report_module.CONSISTENCY_INSUFFICIENT_N
    # 낙폭은 R 공간만 행에 싣는다(견적 %는 코호트 간 비교 불가라 행에 없다 — quant REFUTE F1).
    assert (row["split_is_max_drawdown_r"], row["split_oos_max_drawdown_r"]) == (0.0, 0.0)
    assert "split_is_max_drawdown_pct" not in row


def test_an_old_schema_report_is_not_reused_as_a_new_row(tmp_path) -> None:
    """판이 다른 성적표(격자 채점 시절)는 재사용되지 않는다 — run_id 소금 옆의 2차 방어."""
    runs = tmp_path / "runs"
    run_dir = runs / "replay-old"
    run_dir.mkdir(parents=True)
    payload = {"run_id": run_dir.name, "report_version": 1, "economics": {}, "funnel": {}}
    (run_dir / "report.json").write_text(json.dumps(payload), encoding="utf-8")

    current_digest = driver_module.runtime_source_content_digest()
    assert batch._existing_report(
        runs, run_dir.name, expected_runtime_source_digest=current_digest
    ) is None

    payload["report_version"] = driver_module.REPORT_VERSION
    (run_dir / "report.json").write_text(json.dumps(payload), encoding="utf-8")
    assert batch._existing_report(
        runs, run_dir.name, expected_runtime_source_digest=current_digest
    ) is None

    payload["runtime_source_digest"] = "old-dirty-tree"
    (run_dir / "report.json").write_text(json.dumps(payload), encoding="utf-8")
    assert batch._existing_report(
        runs, run_dir.name, expected_runtime_source_digest=current_digest
    ) is None

    # 3차 방어(2026-09-03 safety REFUTE 채택): 같은 판·같은 소스라도 채점 모드가 다르면
    # 다른 채점 계약 — run_id 소금이 유일 방어가 되지 않게 명시 거부한다.
    payload["runtime_source_digest"] = current_digest
    payload["manage_mode"] = "playbook_only"
    (run_dir / "report.json").write_text(json.dumps(payload), encoding="utf-8")
    assert batch._existing_report(
        runs, run_dir.name, expected_runtime_source_digest=current_digest
    ) is None

    payload["manage_mode"] = batch.DEFAULT_REPLAY_MANAGE_MODE.value
    (run_dir / "report.json").write_text(json.dumps(payload), encoding="utf-8")
    assert batch._existing_report(
        runs, run_dir.name, expected_runtime_source_digest=current_digest
    ) is not None


def test_batch_cli_does_not_hide_capture_failures(monkeypatch) -> None:
    """fundingInfo 가 transport 에서 서빙되므로 CLI 로거 suppression 은 남지 않는다."""
    capture_logger = logging.getLogger("auto_trade.market_data.capture")
    previous_level = capture_logger.level
    capture_logger.setLevel(logging.WARNING)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "auto_trade.research.replay.batch",
            "--dataset", "unused",
            # 계보 인자는 CLI 에서도 필수다 — 기록할 곳 없이 스윕을 돌리지 않는다.
            "--trial-ledger", "unused-ledger",
            "--campaign", "campaign-cli",
        ],
    )
    monkeypatch.setattr(batch, "run_batch", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        batch,
        "SqliteTrialLedger",
        lambda *_args, **_kwargs: SimpleNamespace(register_campaign=lambda campaign: campaign),
    )
    monkeypatch.setattr(batch, "manifest_refs", lambda *_args, **_kwargs: ())
    monkeypatch.setattr(batch, "universe_data_identity", lambda *_args, **_kwargs: "d")
    try:
        batch.main()
        assert capture_logger.level == logging.WARNING
    finally:
        capture_logger.setLevel(previous_level)


def test_the_history_ledger_keeps_both_scoring_modes_of_one_code_and_window(tmp_path) -> None:
    """같은 코드·창·매뉴얼이라도 **채점 권한이 다르면 다른 측정**이다 — 원장이 둘 다 보존한다.

    이 키가 없으면 매뉴얼-only 재채점이 옛 격자 행과 중복 판정되어 조용히 사라진다(원장의
    존재 이유 자체를 무너뜨리는 실패 — ``_append_history`` docstring 참조).
    """
    history = tmp_path / "history"
    base = {
        "source_sha256": "a" * 64,
        "dataset_id": "d-1",
        "step_interval": "5m",
        "playbook_digest": "p" * 64,
    }
    batch._append_history(history, "S1", {**base, "manage_mode": None, "net_r_sum": -1.0})
    batch._append_history(history, "S1", {**base, "manage_mode": "playbook_only", "net_r_sum": -2.0})
    # 같은 모드의 재기록은 여전히 중복(스킵)이다.
    batch._append_history(history, "S1", {**base, "manage_mode": "playbook_only", "net_r_sum": -9.9})

    rows = [
        json.loads(line)
        for line in (history / "S1.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [row["manage_mode"] for row in rows] == [None, "playbook_only"]
    assert [row["net_r_sum"] for row in rows] == [-1.0, -2.0]


def test_a_manual_for_an_unscored_strategy_is_refused(tmp_path, monkeypatch) -> None:
    """이 배치가 돌리지 않는 전략의 매뉴얼은 조용히 무시되지 않는다(반영 안 된 입력 = 거짓 성적표)."""
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "manifest.json").write_text(
        json.dumps({"dataset_id": "d-1", "digest": "d" * 64}), encoding="utf-8"
    )

    with pytest.raises(ValueError, match="does not score"):
        batch.run_batch(
            dataset,
            strategy_ids=["strategy-a"],
            playbooks={"strategy-b": _SUPPLIED_MANUAL},
            runs_root=tmp_path / "runs",
            batches_root=tmp_path / "batches",
        **_lineage(tmp_path),
    )


def test_a_sweep_records_one_trial_per_strategy_and_refuses_to_run_unrecorded(
    tmp_path, monkeypatch
) -> None:
    """스윕은 계보 없이 돌지 않고, 전략마다 **자기 trial 행**을 남긴다 (검수 S1 #4 · S2 #7).

    구판 배치는 ``trial_ledger`` 없이 ``run_replay`` 를 불렀다 — 19 전략 스윕 전량이 원장에
    한 줄도 남지 않았고(다중 시험 보정의 분모 0), 그 상태가 조용했다.
    """
    _short_runs(monkeypatch)
    dataset = build_dataset(tmp_path / "btc")
    lineage = _lineage(tmp_path)

    with pytest.raises(ValueError, match="record its lineage"):
        batch.run_batch(
            dataset,
            strategy_ids=[_BUNDLE_WEAPON],
            runs_root=tmp_path / "runs-none",
            batches_root=tmp_path / "batches-none",
            trial_ledger=None,
            campaign_id="campaign-batch",
        )

    batch.run_batch(
        dataset,
        strategy_ids=[_BUNDLE_WEAPON, "B_breakout_day"],
        runs_root=tmp_path / "runs",
        batches_root=tmp_path / "batches",
        **lineage,
    )

    connection = sqlite3.connect(tmp_path / "trials.sqlite3")
    try:
        rows = connection.execute(
            "SELECT hypothesis FROM trial_records WHERE campaign_id = ? ORDER BY hypothesis",
            ("campaign-batch",),
        ).fetchall()
        spent = connection.execute("SELECT COUNT(*) FROM holdout_access").fetchone()[0]
    finally:
        connection.close()

    assert [row[0] for row in rows] == [
        f"strategy sweep: {_BUNDLE_WEAPON}",
        "strategy sweep: B_breakout_day",
    ]
    # 스윕은 최종 홀드아웃을 열지 않는다 — 열람은 승격 평가 런의 명시 행위다.
    assert spent == 0
