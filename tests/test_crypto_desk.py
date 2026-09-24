"""관제 데스크(:9103) 계약 잠금 — safety REFUTE(2026-08-01) S2 #2 봉합.

이 저장소에서 runtime 기동/정지와 kill 래치 trip/clear에 닿는 유일한 네트워크 리스너의
안전 계약 4종을 잠근다. 어떤 테스트도 실제 ``./ctl``·kill CLI를 실행하지 않는다 —
전부 거부 경로(403/400) 또는 read-only 정적 검사만 친다.
"""
from __future__ import annotations

import inspect
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import scripts.ops.crypto_desk as desk


@pytest.fixture(autouse=True)
def isolated_interpretation_store(monkeypatch, tmp_path):
    from dashboard.desk_interpretation import initialize_archive

    path = tmp_path / "ollama_content_interpretation.sqlite3"
    initialize_archive(path)
    monkeypatch.setattr(desk, "_interpretation_db_path", lambda: path)


@pytest.fixture()
def desk_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), desk.DeskHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _post(base: str, path: str, payload: dict, headers: dict) -> tuple[int, dict]:
    request = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def test_post_without_desk_header_is_rejected(desk_server):
    """잠금 ②: 커스텀 헤더 없는 POST(form-CSRF 클래스) = 403, 부작용 0."""
    code, body = _post(desk_server, "/api/ctl", {"target": "bot", "action": "stop"}, {})
    assert code == 403
    assert "desk header" in body["error"]
    code, body = _post(desk_server, "/api/kill", {"op": "manual", "reason": "x"}, {})
    assert code == 403


def test_a_failed_kill_cli_is_reported_as_failure_not_done(desk_server, monkeypatch):
    """C10-14 safety review S2 #1: a kill CLI exit != 0 (e.g. the v3 operator inbox write failed)
    must reach the operator as a failure — HTTP 502 + ``error`` — never as a silent "완료"."""
    monkeypatch.setattr(
        desk, "_run_kill", lambda op, reason: {"code": 1, "output": "kill-manual: v3 operator inbox write FAILED"}
    )
    code, body = _post(desk_server, "/api/kill", {"op": "manual", "reason": "x"}, {"X-Crypto-Desk": "1"})
    assert code == 502
    assert body["error"] == "exit 1: kill-manual: v3 operator inbox write FAILED"
    monkeypatch.setattr(desk, "_run_kill", lambda op, reason: {"code": 0, "output": "MANUAL KILL TRIPPED"})
    code, body = _post(desk_server, "/api/kill", {"op": "manual", "reason": "x"}, {"X-Crypto-Desk": "1"})
    assert code == 200 and "error" not in body


def test_cross_origin_post_is_rejected_even_with_header(desk_server):
    """잠금 ③: 타 Origin은 헤더가 있어도 403."""
    code, body = _post(
        desk_server,
        "/api/ctl",
        {"target": "bot", "action": "stop"},
        {"X-Crypto-Desk": "1", "Origin": "http://evil.example"},
    )
    assert code == 403
    assert "cross-origin" in body["error"]


def test_disallowed_ctl_combinations_never_reach_subprocess(desk_server):
    """잠금 ①: allowlist 밖 조합 = 400 (subprocess 미도달)."""
    for target, action in (
        ("bot", "delete"),
        ("all", "restart"),
        ("dash", "status; rm -rf /"),
        ("../ctl", "start"),
    ):
        code, body = _post(
            desk_server,
            "/api/ctl",
            {"target": target, "action": action},
            {"X-Crypto-Desk": "1"},
        )
        assert code == 400, (target, action)
        assert "disallowed" in body["error"]


def test_responses_carry_antiframing_and_ownership_headers(desk_server):
    """클릭재킹 봉합(S2 #1) + 포트 소유증명 서명(S2 #3)이 모든 표면에 실린다."""
    with urllib.request.urlopen(desk_server + "/", timeout=5) as resp:
        assert resp.headers["X-Frame-Options"] == "DENY"
        assert "frame-ancestors 'none'" in resp.headers["Content-Security-Policy"]
        assert resp.headers["X-Crypto-Desk-Server"] == "1"


def test_notifier_loop_is_observation_only():
    """잠금 ④: 배경 폴러는 어떤 제어 경로도 호출하지 않는다(무인 kill/기동 원천 배제)."""
    source = inspect.getsource(desk._notifier_loop)
    assert "_run_ctl" not in source
    assert "_run_kill" not in source
    assert "subprocess" not in source  # 알림은 _notify(osascript) 헬퍼 경유뿐


def test_bind_host_is_loopback_constant():
    assert desk.DESK_HOST == "127.0.0.1"


# ── 셀 졸업 승인 큐 (졸업 루프 완결 2026-08-05) — 데스크 apply 경로 종단 잠금 ──


def _graduation_fixture(tmp_path, monkeypatch):
    """봇 proof lane 그대로: fold → 제안 기록 → 데스크가 그 제안을 승인하는 전체 사슬."""
    import sys

    sys.path.insert(0, "scripts/ops")
    import desk_data
    from datetime import datetime, timedelta, timezone

    from auto_trade.research.learn import calibration
    from auto_trade.research.learn.graduation_proposals import SqliteGraduationProposalStore
    from tests.auto_trade.research.learn.test_graduation_proofs import (
        StaticShadowFillReader,
        _config,
        _position,
    )

    now = datetime(2026, 7, 17, 10, 0, tzinfo=timezone.utc)
    calibration_db = tmp_path / "calibration.sqlite3"
    learning_db = tmp_path / "learning.sqlite3"
    store = calibration.SqliteCalibrationStore(calibration_db, config=_config())
    fills = _position("a", 0.6, now, now + timedelta(seconds=1))
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=now + timedelta(seconds=1)
    )
    as_of = now + timedelta(seconds=2)
    candidates = store.evaluate_graduation_candidates(as_of=as_of)
    proposals = SqliteGraduationProposalStore(learning_db)
    proposals.record_candidates(candidates, now=as_of)

    monkeypatch.setattr(desk_data, "_GRAD_CALIBRATION_DB", calibration_db)
    monkeypatch.setattr(desk_data, "_GRAD_LEARNING_DB", learning_db)
    # 데스크 조회가 봇과 같은 계약 digest 를 쓰도록 config 동일화
    desk_data._CACHE.pop("graduation_queue", None)
    return desk_data, store, calibration_db


def test_desk_graduation_queue_quotes_the_proposal(tmp_path, monkeypatch):
    desk_data, store, _ = _graduation_fixture(tmp_path, monkeypatch)
    # 데스크 store 인스턴스는 기본 config 라 digest 가 다르면 필터링된다 — 테스트 config 로
    # 만든 제안이 보이는지는 digest 를 맞춘 직접 조회로 검증한다(계약 필터 자체가 잠금 대상).
    from auto_trade.research.learn.graduation_proposals import SqliteGraduationProposalStore

    rows = SqliteGraduationProposalStore(
        desk_data._GRAD_LEARNING_DB
    ).proposals(config_digest=store.config_digest, code_digest=store.code_digest)
    assert len(rows) == 1
    assert rows[0].proposed_state == "armed_tiered"
    assert rows[0].eligible is True


def test_desk_graduation_apply_arms_the_cell_end_to_end(tmp_path, monkeypatch):
    desk_data, store, calibration_db = _graduation_fixture(tmp_path, monkeypatch)
    from datetime import timedelta
    from auto_trade.research.learn.graduation_proposals import SqliteGraduationProposalStore

    candidate = SqliteGraduationProposalStore(
        desk_data._GRAD_LEARNING_DB
    ).proposals(config_digest=store.config_digest, code_digest=store.code_digest)[0]
    payload = {
        "strategy_id": candidate.strategy_id,
        "regime": candidate.regime,
        "side": candidate.side.value,
        "style": candidate.style,
        "evidence_digest": candidate.evidence_digest,
    }
    # 데스크 apply 는 기본 config store 를 쓰지만 전이 커밋은 게이트 재검증을 통과해야 한다 —
    # 테스트 config(minimum_cell_n_eff=1)로 열어야 봇과 같은 판정이 된다: apply 함수가 여는
    # store 를 같은 config 로 강제한다.
    import auto_trade.research.learn.calibration as calibration_mod
    from tests.auto_trade.research.learn.test_graduation_proofs import _config

    real_store_cls = calibration_mod.SqliteCalibrationStore
    monkeypatch.setattr(
        calibration_mod,
        "SqliteCalibrationStore",
        lambda path, config=None: real_store_cls(path, config=_config()),
    )
    result = desk_data.graduation_apply(payload)
    assert result["ok"] is True, result
    assert result["armed"] is True
    assert result["state"] == "armed_tiered"

    # 원장 확인: 전이 커밋 + lookup graduated. 승인 전이는 실제 벽시계로 기록되므로
    # 조회 시각도 벽시계 기준이어야 전이가 보인다(과거 시각 조회 = 전이 이전 = PIT 정상).
    from datetime import datetime, timezone

    # Calibration transitions are intentionally causal at a strict cut: a transition cannot affect
    # a decision stamped at the exact same instant.  Windows' coarse wall clock can return the very
    # transition timestamp here, so query the first representable instant after it instead of making
    # this E2E test depend on clock resolution.
    real_now = datetime.now(timezone.utc) + timedelta(microseconds=1)
    edge = store.lookup(
        candidate.cell_key,
        real_now,
        scenario_id="scn-x",
        liquidity_state="normal",
        expires_at=real_now + timedelta(hours=1),
        capacity_notional=50_000.0,
    )
    assert edge.graduated is True


def test_desk_graduation_apply_rejects_malformed_and_forged(tmp_path, monkeypatch):
    """grok S1 잠금: verified 류 신뢰 입력은 계약에서 사라졌고, 위조 digest 는 서버
    재계산 바인딩에서 거부된다(빈 DB 셀 = 단조성/게이트 미달로도 거부)."""
    desk_data, _, _ = _graduation_fixture(tmp_path, monkeypatch)
    assert desk_data.graduation_apply({})["ok"] is False
    forged = desk_data.graduation_apply(
        {
            "strategy_id": "s", "regime": "r", "side": "long", "style": "swing",
            "evidence_digest": "forged",
        }
    )
    assert forged["ok"] is False
    assert "거부" in forged["error"]


# ── 초안 → 번들 생성기: 파라미터 변주축 (A3-b) ──
#   오버라이드는 replay 조립이 SPEC 에 얹으므로(app/composition._apply_parameter_overrides)
#   더 이상 "미배선"으로 거절하지 않는다. 남는 fail-closed 는 **선언되지 않은 키** 하나다.


def _bundle_generator(tmp_path, monkeypatch, document):
    """LLM 산출만 고정하고 나머지(무기고 SPEC 대조·실물 번들 검증·저장)는 실물 그대로."""
    import sys

    sys.path.insert(0, "scripts/ops")
    import desk_data
    from scripts.llm import ollama_client

    monkeypatch.setattr(desk_data, "_BUNDLES_DIR", tmp_path / "bundles")
    monkeypatch.setattr(
        ollama_client, "generate_json", lambda *args, **kwargs: dict(document)
    )
    desk_data._CACHE.pop("arsenal_specs", None)
    return desk_data


def test_desk_bundle_generation_accepts_a_declared_parameter_override(
    tmp_path, monkeypatch
):
    """선언된 다이얼을 바꾼 번들은 저장된다 — 실행에서 조립이 그대로 받는 형태다."""
    document = {
        "bundle_id": "a5-tighter-trend",
        "strategy_id": "A5_htf_day_pullback",
        "notes": "HTF 추세강도 문턱을 올린 변주",
        "parameter_overrides": {"a5_htf_min_separation_atr": 1.5},
        "playbook": {"playbook_id": "none", "steps": []},
    }
    desk_data = _bundle_generator(tmp_path, monkeypatch, document)

    result = desk_data.generate_bundle_from_draft(7, "A5 를 더 강한 추세에서만")

    assert result.get("ok") is True, result
    saved = json.loads(
        (tmp_path / "bundles" / result["file"]).read_text(encoding="utf-8")
    )
    assert saved["parameter_overrides"] == {"a5_htf_min_separation_atr": 1.5}
    # 저장된 문서가 조립 seam 을 실제로 통과하는지 — 여기까지 와야 "실행 가능한 번들"이다.
    from auto_trade.app.composition import assemble_weapons
    from auto_trade.research.replay.bundle import load_bundle_file

    bundle = load_bundle_file(tmp_path / "bundles" / result["file"])
    spec = assemble_weapons(
        strategy_ids=(bundle.strategy_id,),
        parameter_overrides=bundle.parameter_overrides,
    ).strategy_registry.require(bundle.strategy_id)
    assert spec.parameters["a5_htf_min_separation_atr"] == 1.5


def test_desk_bundle_generation_rejects_an_undeclared_parameter_override(
    tmp_path, monkeypatch
):
    """SPEC 에 없는 키는 여기서 죽는다 — 실행에서 반드시 거절될 번들을 만들지 않는다."""
    document = {
        "bundle_id": "a5-typo",
        "strategy_id": "A5_htf_day_pullback",
        "notes": "오타난 다이얼",
        "parameter_overrides": {"a5_htf_min_separation": 1.5},
        "playbook": {"playbook_id": "none", "steps": []},
    }
    desk_data = _bundle_generator(tmp_path, monkeypatch, document)

    result = desk_data.generate_bundle_from_draft(8, "A5 변주")

    assert "ok" not in result
    assert "a5_htf_min_separation" in result["error"]
    assert not (tmp_path / "bundles").exists()  # 거절된 번들은 디스크에 남지 않는다


def test_desk_bundle_generation_rebuilds_a_construction_bound_override(
    tmp_path, monkeypatch
):
    """생성자 다이얼도 저장되고 manifest factory가 실제 도면을 다시 만든다."""
    document = {
        "bundle_id": "l1-slower-trigger",
        "strategy_id": "L1_fvg_reclaim_day",
        "notes": "트리거 대기를 늘린 변주",
        "parameter_overrides": {"fvg_entry_trigger_wait_seconds": 1800},
        "playbook": {"playbook_id": "none", "steps": []},
    }
    desk_data = _bundle_generator(tmp_path, monkeypatch, document)

    result = desk_data.generate_bundle_from_draft(9, "L1 대기 연장")

    assert result.get("ok") is True, result
    from auto_trade.app.composition import assemble_weapons
    from auto_trade.research.replay.bundle import load_bundle_file

    bundle = load_bundle_file(tmp_path / "bundles" / result["file"])
    weapons = assemble_weapons(
        strategy_ids=(bundle.strategy_id,),
        parameter_overrides=bundle.parameter_overrides,
    )
    spec = weapons.strategy_registry.require(bundle.strategy_id)
    blueprint = weapons.blueprint_registry.require_exact(bundle.strategy_id, spec.blueprint_id)
    assert blueprint.entry_trigger_wait_seconds == 1800

    # factory-backed 생성자 다이얼도 이제 프롬프트/직접 변주 메뉴의 정식 축이다.
    specs = desk_data._arsenal_specs()
    assert "fvg_entry_trigger_wait_seconds" in specs["L1_fvg_reclaim_day"]["parameters"]
    assert specs["L1_fvg_reclaim_day"]["construction_bound"] == [
        "fvg_entry_trigger_wait_seconds",
    ]


# ── 자동매매 토글 = 봇 수명주기 SSOT (대표님 계약 2026-08-10) ──
#   ON  → 앱을 꺼도 봇은 계속 돈다
#   OFF → 앱을 끄면 전부 꺼진다
# 앱 수명주기가 봇을 소유하던 구 계약(열린 포지션 유무로 판정)을 대체한다.


@pytest.fixture()
def toggle(tmp_path, monkeypatch):
    """토글 파일을 tmp 로 격리 — 실제 런타임 상태를 건드리지 않는다."""
    flag = tmp_path / "autotrade_enabled"
    monkeypatch.setattr(desk, "_AUTOTRADE_FLAG", flag)
    return flag


def test_autotrade_toggle_is_durable_and_defaults_off(toggle):
    assert desk.autotrade_enabled() is False
    desk.set_autotrade(True)
    assert toggle.is_file()          # 재부팅을 견디는 디스크 상태
    assert desk.autotrade_enabled() is True
    desk.set_autotrade(False)
    assert not toggle.exists()
    assert desk.autotrade_enabled() is False


def test_teardown_keeps_the_bot_while_autotrade_is_on(toggle, monkeypatch):
    """ON 이면 앱을 꺼도 봇은 남는다 — 열린 포지션 유무와 무관하다."""
    desk.set_autotrade(True)
    calls = _stub_ctl(monkeypatch, open_positions=0)

    desk._teardown(owner_token=None)

    assert "stop_bot" not in calls, "자동매매 ON 인데 teardown 이 봇을 정지시켰다"
    # 구 대시보드(:9102) 정리 단계는 U-i 은퇴 완료로 사라졌다 — 부활하면 존재하지 않는
    # CLI 함수를 불러 teardown 이 통째로 죽는다.
    assert not hasattr(crypto_ctl_module(), "stop_dash")


def test_teardown_never_stops_the_bot_even_when_autotrade_is_off(toggle, monkeypatch):
    """대표님 계약 2026-09-03: 앱 종료와 봇 수명 완전 분리 — teardown 은 어떤 토글 상태에서도
    봇을 건드리지 않는다(구 2026-08-10 계약의 OFF-절반 대체). 실사고: ctl 수동 기동 봇(토글
    OFF)이 포지션 2건을 들고 있는데 앱 종료가 봇을 죽였다 — "설계한 적 없다"."""
    desk.set_autotrade(False)
    calls = _stub_ctl(monkeypatch, open_positions=3)

    desk._teardown(owner_token=None)

    assert "stop_bot" not in calls, "앱 종료 teardown 이 봇을 정지시켰다 (2026-09-03 분리 계약 위반)"


def crypto_ctl_module():
    import crypto_ctl

    return crypto_ctl


def _stub_ctl(monkeypatch, *, open_positions):
    """crypto_ctl 의 부작용을 전부 가로채고 호출 이름만 수집한다(실제 프로세스 조작 0)."""
    crypto_ctl = crypto_ctl_module()

    calls: list[str] = []

    def _record(name, result=0):
        def _fn(*_args, **_kwargs):
            calls.append(name)
            return result
        return _fn

    monkeypatch.setattr(crypto_ctl, "stop_bot", _record("stop_bot"))
    monkeypatch.setattr(crypto_ctl, "open_positions", lambda: open_positions)
    monkeypatch.setattr(crypto_ctl, "port_listener_pids", lambda _port: [])
    monkeypatch.setattr(desk, "_port_in_use", lambda _port: False)
    monkeypatch.setattr(desk, "_owner_is_current", lambda _token: True)

    class _NullLease:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    monkeypatch.setattr(desk, "_lifecycle_lease", lambda: _NullLease())
    return calls


# ── 전략 카드 홀드아웃 라벨 (A6 과적합 가드의 표시 배선) ──────────────────────────
def _desk_data():
    import sys

    sys.path.insert(0, "scripts/ops")
    import desk_data

    return desk_data


def test_replay_scorecards_project_the_holdout_split(tmp_path, monkeypatch):
    """배치 행의 ``split_*`` 가 전략 카드까지 도달한다 — 그리고 옛 행의 **부재도** 도달한다.

    구 성적표(batch_version<=4)는 홀드아웃을 측정한 적이 없다. 그 행을 라벨 없이 내보내면
    화면에서 '가드 통과'와 구분되지 않으므로, 부재는 None 으로 남아 UI 가 미측정이라 적는다.
    """
    desk_data = _desk_data()
    batches = tmp_path / "data" / "replay" / "batches"
    batches.mkdir(parents=True)
    (batches / "BTCUSDT_5y__5m.json").write_text(
        json.dumps(
            {
                "batch_version": 5,
                "symbol": "BTCUSDT",
                "step_interval": "5m",
                "window": {"start": "2021-01-01", "end": "2026-01-01"},
                "holdout_split": {
                    "fraction": 0.2,
                    "attribution": "entry_fill_time",
                    "minimum_cohort_trades": 30,
                },
                "rows": [
                    {
                        "strategy_id": "GRADED",
                        "closes": 120,
                        "candidates": 900,
                        "win_rate": 0.45,
                        "net_r_sum": 12.0,
                        "split_available": True,
                        "split_boundary_at": "2025-01-01T00:00:00+00:00",
                        "split_is_closes": 90,
                        "split_oos_closes": 30,
                        "split_is_expectancy_r": 0.21,
                        "split_oos_expectancy_r": -0.08,
                        "split_consistency": "is+oos-",
                    },
                    {
                        "strategy_id": "LEGACY",
                        "closes": 15,
                        "candidates": 100,
                        "net_r_sum": -3.0,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(desk_data, "PROJECT_ROOT", tmp_path)

    cards = desk_data._replay_scorecards()

    graded = cards["GRADED"][0]
    assert graded["holdout"] == "is+oos-"
    assert graded["holdout_kr"] == desk_data.HOLDOUT_CONSISTENCY_KR["is+oos-"]
    assert (graded["holdout_is_r"], graded["holdout_oos_r"]) == (0.21, -0.08)
    assert graded["holdout_oos_closes"] == 30

    legacy = cards["LEGACY"][0]
    assert legacy["holdout"] is None and legacy["holdout_kr"] is None


def test_a_learning_not_frozen_row_is_named_not_shown_as_a_guard(tmp_path, monkeypatch):
    """학습이 런 안에서 갱신된 성적표는 '가드 무효'라고 화면이 말한다 — 부호 라벨로 위장 금지."""
    desk_data = _desk_data()
    batches = tmp_path / "data" / "replay" / "batches"
    batches.mkdir(parents=True)
    (batches / "b.json").write_text(
        json.dumps(
            {
                "batch_version": 5,
                "symbol": "BTCUSDT",
                "window": {"start": "2021-01-01", "end": "2026-01-01"},
                "rows": [
                    {
                        "strategy_id": "FITTED",
                        "closes": 80,
                        "candidates": 400,
                        "split_learning_state": "in_run_fitted",
                        "split_consistency": "learning_not_frozen",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(desk_data, "PROJECT_ROOT", tmp_path)

    card = desk_data._replay_scorecards()["FITTED"][0]
    assert card["holdout"] == "learning_not_frozen"
    assert card["holdout_kr"] == "학습 미고정 — 가드 무효"


def test_the_strategy_card_renders_the_holdout_label():
    """생산자만 만들고 끝내지 않는다(§3-O) — 카드가 실제로 그 키를 읽는지 정적 확인."""
    from pathlib import Path

    ui = _ui_source()
    assert "holdoutLabel" in ui and "${holdoutLabel(t)}" in ui
    assert "t.holdout_kr" in ui
    assert "홀드아웃 미측정(구 성적표)" in ui
    # 백테스트 콘솔의 분할 표는 **R 공간** 낙폭을 읽는다(견적 %는 비교 불가라 부기일 뿐).
    assert "x.max_drawdown_r" in ui and "재시작기준·비교불가" in ui
    assert "sp.learning_state" in ui


# ══ LLM 역할 분리 — 상시 복기 제거, 명시 콘텐츠 해석만 허용 ════════════════════════


def test_legacy_llm_review_surface_is_not_served_or_rendered(desk_server):
    for path in ("/api/llm/reviews", "/api/llm/status"):
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(desk_server + path, timeout=20)
        assert caught.value.code == 404
    ui = _ui_source()
    assert "/api/llm/reviews" not in ui
    assert "loadLlmReviews" not in ui
    assert "LLM 복기" not in ui


def test_explicit_content_interpretation_is_the_only_dashboard_llm_post(
    desk_server, monkeypatch
):
    queued = {
        "available": True,
        "items": [{"source_key": "n1", "evidence_id": "ev_" + "a" * 64}],
        "queued": 1,
        "errors": [],
        "reason": None,
    }
    seen = []
    monkeypatch.setattr(
        desk,
        "_request_content_interpretation",
        lambda items: seen.append(items) or {**queued, "busy": False, "started": True},
    )

    code, body = _post(
        desk_server,
        "/api/llm/interpret-content",
        {"items": [{"kind": "news", "source_key": "n1"}]},
        {"X-Crypto-Desk": "1"},
    )

    assert code == 202
    assert body["started"] is True and body["items"] == queued["items"]
    assert seen == [[{"kind": "news", "source_key": "n1"}]]
    ui = _ui_source()
    assert "/api/llm/interpret-content" in ui
    assert "/api/llm/status" not in ui
    assert "선택 원문 해석 요청" in ui


def test_content_queue_persists_only_the_exact_server_verified_source(tmp_path, monkeypatch):
    from dashboard import desk_interpretation as archive
    desk_data = _desk_data()

    store = tmp_path / archive.STORE_NAME
    markets = {
        "news": [
            {"seq": 1, "title": "첫 뉴스", "source": "Fixture"},
            {"seq": 2, "title": "선택 뉴스", "source": "Fixture"},
        ],
        "public_figures": {"rows": [
            {"post_id": "p1", "title": "선택하지 않은 발언"},
        ]},
    }
    monkeypatch.setattr(desk, "_interpretation_db_path", lambda: store)
    monkeypatch.setattr(desk, "_reader", lambda: object())
    monkeypatch.setattr(desk_data, "markets_payload", lambda _reader: markets)

    result = desk._queue_content_interpretation([
        {"kind": "news", "source_key": "2"},
    ])

    assert result["queued"] == 1 and result["items"][0]["source_key"] == "2"
    saved = archive.read_interpretation(store, result["items"][0]["evidence_id"])
    assert saved["raw_snapshot"]["title"] == "선택 뉴스"
    with sqlite3.connect(store) as connection:
        assert connection.execute("SELECT count(*) FROM desk_evidence").fetchone()[0] == 1


def test_content_queue_surfaces_persistence_failure_as_the_reason(tmp_path, monkeypatch):
    from dashboard import desk_interpretation as archive
    desk_data = _desk_data()

    monkeypatch.setattr(desk, "_interpretation_db_path", lambda: tmp_path / archive.STORE_NAME)
    monkeypatch.setattr(desk, "_reader", lambda: object())
    monkeypatch.setattr(desk_data, "markets_payload", lambda _reader: {
        "news": [{"seq": 7, "title": "저장 실패 뉴스"}],
    })
    monkeypatch.setattr(
        archive,
        "capture_content",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(sqlite3.OperationalError("disk busy")),
    )

    result = desk._queue_content_interpretation([
        {"kind": "news", "source_key": "7"},
    ])

    assert result["available"] is False and result["queued"] == 0
    assert result["reason"].startswith("원문 저장 실패")
    assert "OperationalError: disk busy" in result["reason"]


# ══ 백테스트 페이지 1급화 (U2) — 성적표 비교 · 파라미터 변주 ═══════════════════════


def _batch_file(tmp_path, name, *, digest, step, rows, manage_mode="playbook_only"):
    batches = tmp_path / "data" / "replay" / "batches"
    batches.mkdir(parents=True, exist_ok=True)
    (batches / name).write_text(
        json.dumps({
            "batch_version": 5, "symbol": "BTCUSDT", "step_interval": step,
            "dataset_id": "BTCUSDT_x", "dataset_digest": digest, "manage_mode": manage_mode,
            "window": {"start": "2026-07-01", "end": "2026-07-30"}, "rows": rows,
        }),
        encoding="utf-8",
    )


def test_replay_comparison_puts_two_scorecards_side_by_side(tmp_path, monkeypatch):
    desk_data = _desk_data()
    _batch_file(tmp_path, "a__5m.json", digest="d1", step="5m", rows=[{
        "strategy_id": "A5", "closes": 10, "candidates": 100, "entry_fills": 10,
        "add_fills": 2,
        "win_rate": 0.4, "net_r_sum": -2.0, "expectancy_r": -0.2, "profit_factor": 0.5,
        "split_consistency": "is+oos-", "split_is_expectancy_r": 0.2,
        "split_oos_expectancy_r": -0.1, "split_oos_closes": 3,
    }])
    _batch_file(tmp_path, "b__5m.json", digest="d1", step="5m", rows=[{
        "strategy_id": "A6", "closes": 14, "candidates": 120, "entry_fills": 14,
        "add_fills": 3,
        "win_rate": 0.5, "net_r_sum": 1.0, "expectancy_r": 0.07, "profit_factor": 1.2,
    }])
    monkeypatch.setattr(desk_data, "_REPLAY_RUNS_ROOT", tmp_path / "no_runs")
    monkeypatch.setattr(desk_data, "_REPLAY_BATCHES_ROOT", tmp_path / "data" / "replay" / "batches")

    entries = {e["id"]: e for e in desk_data.replay_entries()}
    ids = sorted(entries)
    assert len(ids) == 2
    a = next(i for i in ids if "A5" in i)
    b = next(i for i in ids if "A6" in i)

    out = desk_data.replay_comparison(a, b)
    assert out["available"] is True
    rows = {r["key"]: r for r in out["rows"]}
    assert rows["closes"]["a"] == 10 and rows["closes"]["b"] == 14 and rows["closes"]["delta"] == 4
    assert rows["entry_fills"]["a"] == 10 and rows["add_fills"]["a"] == 2
    assert rows["add_fills"]["delta"] == 1
    assert rows["net_r_sum"]["delta"] == 3.0
    assert rows["win_rate_pct"]["a"] == 40.0 and rows["win_rate_pct"]["b"] == 50.0
    # 홀드아웃은 A 만 측정됐다 — 미기록을 0 으로 위장하지 않고 사유를 단다.
    assert rows["holdout_oos_r"]["a"] == -0.1
    assert rows["holdout_oos_r"]["b"] is None and rows["holdout_oos_r"]["delta"] is None
    assert "미기록" in rows["holdout_oos_r"]["note"]
    # 배치 행은 틱 수를 기록하지 않는다 — 그 축은 양쪽 다 미기록이다.
    assert rows["ticks"]["a"] is None and rows["ticks"]["delta"] is None
    assert out["a"]["holdout_kr"] == desk_data.HOLDOUT_CONSISTENCY_KR["is+oos-"]
    assert out["b"]["missing_note"]                        # 구 성적표 부재 명시
    assert out["warnings"] == []                           # 같은 데이터셋·틱·관리 = 경고 없음


def test_replay_comparison_warns_when_the_two_runs_are_not_comparable(tmp_path, monkeypatch):
    """다른 창·다른 틱·다른 관리권한 비교를 막지는 않되 **말은 한다**(숨김도 침묵도 금지)."""
    desk_data = _desk_data()
    _batch_file(tmp_path, "a__5m.json", digest="d1", step="5m", rows=[
        {"strategy_id": "A5", "closes": 10, "candidates": 100, "net_r_sum": -2.0}])
    _batch_file(tmp_path, "b__15m.json", digest="d2", step="15m", manage_mode="full", rows=[
        {"strategy_id": "A5", "closes": 3, "candidates": 20, "net_r_sum": 1.0}])
    monkeypatch.setattr(desk_data, "_REPLAY_RUNS_ROOT", tmp_path / "no_runs")
    monkeypatch.setattr(desk_data, "_REPLAY_BATCHES_ROOT", tmp_path / "data" / "replay" / "batches")

    ids = [e["id"] for e in desk_data.replay_entries()]
    out = desk_data.replay_comparison(*ids)

    joined = " ".join(out["warnings"])
    assert "데이터셋이 다릅니다" in joined
    assert "틱 간격" in joined
    assert "관리 권한" in joined


def test_replay_comparison_names_a_missing_scorecard(tmp_path, monkeypatch):
    desk_data = _desk_data()
    monkeypatch.setattr(desk_data, "_REPLAY_RUNS_ROOT", tmp_path / "no_runs")
    monkeypatch.setattr(desk_data, "_REPLAY_BATCHES_ROOT", tmp_path / "no_batches")

    out = desk_data.replay_comparison("batch:nope.json#A5", "run:nope")
    assert out["available"] is False and "찾지 못했습니다" in out["reason"]


def test_strategy_dials_quote_the_live_spec_values():
    """변주 폼 재료 = SPEC 실값이며 factory-backed 생성자 다이얼도 포함한다."""
    desk_data = _desk_data()
    desk_data._CACHE.pop("arsenal_specs", None)

    dials = desk_data.strategy_dials("L1_fvg_reclaim_day")

    assert dials["available"] is True
    keys = {d["key"] for d in dials["dials"]}
    assert keys, "다이얼이 하나도 없습니다"
    assert "fvg_entry_trigger_wait_seconds" in keys
    assert "fvg_entry_trigger_wait_seconds" in dials["construction_bound"]
    trigger_wait = next(
        dial for dial in dials["dials"] if dial["key"] == "fvg_entry_trigger_wait_seconds"
    )
    assert trigger_wait["construction_bound"] is True
    for dial in dials["dials"]:
        assert dial["value"] is not None                       # 현재값 없는 슬롯 금지

    assert desk_data.strategy_dials("NOPE")["available"] is False


def test_parameter_variation_saves_a_runnable_bundle(tmp_path, monkeypatch):
    """변주는 LLM 을 거치지 않고 **적은 값 그대로** 저장되고, 조립 seam 을 실제로 통과한다."""
    desk_data = _desk_data()
    bundles = tmp_path / "bundles"
    monkeypatch.setattr(desk_data, "_BUNDLES_DIR", bundles)
    desk_data._CACHE.pop("arsenal_specs", None)

    result = desk_data.save_parameter_variation(
        "A5_htf_day_pullback", {"a5_htf_min_separation_atr": "1.5"}
    )

    assert result.get("ok") is True, result
    saved = json.loads((bundles / result["file"]).read_text(encoding="utf-8"))
    assert saved["parameter_overrides"] == {"a5_htf_min_separation_atr": 1.5}

    from auto_trade.app.composition import assemble_weapons
    from auto_trade.research.replay.bundle import load_bundle_file

    bundle = load_bundle_file(bundles / result["file"])
    spec = assemble_weapons(
        strategy_ids=(bundle.strategy_id,),
        parameter_overrides=bundle.parameter_overrides,
    ).strategy_registry.require(bundle.strategy_id)
    assert spec.parameters["a5_htf_min_separation_atr"] == 1.5


def test_parameter_variation_matches_the_assembly_override_contract(tmp_path, monkeypatch):
    """거절/허용 규칙은 조립이 소유한다 — invalid 값은 죽고 factory-backed 값은 실행된다."""
    desk_data = _desk_data()
    bundles = tmp_path / "bundles"
    monkeypatch.setattr(desk_data, "_BUNDLES_DIR", bundles)
    desk_data._CACHE.pop("arsenal_specs", None)

    for overrides, needle in (
        ({"a5_htf_min_separation": 1.5}, "a5_htf_min_separation"),      # 미선언 키
        ({"a5_atr_period": "빠르게"}, "숫자가 아닙니다"),                  # 비수치
        ({}, "변주할 다이얼이 없습니다"),                                  # 빈 변주
    ):
        result = desk_data.save_parameter_variation("A5_htf_day_pullback", overrides)
        assert "ok" not in result and needle in result["error"], (overrides, result)
    assert not bundles.exists(), "거절된 변주가 디스크에 남았습니다"

    bound = desk_data.save_parameter_variation(
        "L1_fvg_reclaim_day", {"fvg_entry_trigger_wait_seconds": 1800}
    )
    assert bound.get("ok") is True, bound

    from auto_trade.app.composition import assemble_weapons
    from auto_trade.research.replay.bundle import load_bundle_file

    bundle = load_bundle_file(bundles / bound["file"])
    weapons = assemble_weapons(
        strategy_ids=(bundle.strategy_id,),
        parameter_overrides=bundle.parameter_overrides,
    )
    spec = weapons.strategy_registry.require(bundle.strategy_id)
    blueprint = weapons.blueprint_registry.require_exact(bundle.strategy_id, spec.blueprint_id)
    assert blueprint.entry_trigger_wait_seconds == 1800

    assert desk_data.save_parameter_variation("NOPE", {"x": 1})["error"]


def test_the_backtest_page_renders_comparison_and_variation(desk_server):
    """생산자만 만들고 끝내지 않는다(§3-O) — 두 엔드포인트와 그 키를 화면이 실제로 읽는다."""
    from pathlib import Path

    with urllib.request.urlopen(desk_server + "/api/replay/entries", timeout=20) as resp:
        entries = json.loads(resp.read())
    assert entries.get("available") is True and isinstance(entries.get("entries"), list)
    with urllib.request.urlopen(
        desk_server + "/api/replay/dials?strategy=A5_htf_day_pullback", timeout=30
    ) as resp:
        dials = json.loads(resp.read())
    assert dials["available"] is True and dials["dials"]

    # 거절 경로를 HTTP 로 친다 — 라우트·CSRF 헤더 계약을 확인하되 디스크에 번들을 남기지 않는다.
    code, body = _post(
        desk_server, "/api/replay/variation",
        {"strategy": "A5_htf_day_pullback", "overrides": {}},
        {"X-Crypto-Desk": "1"},
    )
    assert code == 422 and "error" in body

    ui = _ui_source()
    for needle in ("/api/replay/entries", "/api/replay/compare", "/api/replay/dials",
                   "/api/replay/variation", "btCompare", "btSaveVariation",
                   "btRenderVariationForm"):
        assert needle in ui, f"백테스트 화면에 {needle} 배선이 없습니다"
    # 비교표는 축·차이·경고를 전부 읽는다(빈칸을 조용히 넘기지 않는다).
    for key in ("r.delta", "r.note", "j.warnings", "x.holdout_kr", "x.missing_note"):
        assert key in ui, f"비교 뷰가 생산된 키를 읽지 않습니다: {key}"
    # 15초 페이지 폴링이 입력 중인 변주 값·띄워둔 비교표를 지우지 않는다(로스터 해설 접힘과
    # 같은 계열). 서명이 같으면 재렌더하지 않고, 실패 카드 뒤에는 서명을 지워 복구를 막지 않는다.
    assert "host.getAttribute('data-sig') === signature && $('bt-var-strategy')" in ui
    assert "host.getAttribute('data-sig') === signature && $('bt-cmp-body')" in ui
    assert "$('bt-var-strategy').value" in ui and 'btLoadDials' in ui
    assert "host.removeAttribute('data-sig')" in ui


def test_replay_compare_server_payload_never_emits_the_banned_candidate_label(
    desk_server, monkeypatch,
):
    """금지 라벨은 HTML뿐 아니라 서버가 직렬화한 비교 응답 전체에서도 사라져야 한다."""
    desk_data = _desk_data()
    metrics = {key: 1 for _group, key, _label, _digits, _unit in desk_data._COMPARE_ROWS}

    def entry(entry_id, value):
        return {
            "id": entry_id,
            "source": "run",
            "source_kr": "격리 런",
            "label": entry_id,
            "dataset_digest": "same",
            "step_interval": 1,
            "manage_mode": "LATTICE",
            "holdout": None,
            "holdout_kr": None,
            "missing_note": None,
            "metrics": {key: value for key in metrics},
        }

    monkeypatch.setattr(desk_data, "replay_entries", lambda: [entry("run:a", 1), entry("run:b", 2)])
    with urllib.request.urlopen(
        desk_server + "/api/replay/compare?a=run%3Aa&b=run%3Ab", timeout=20
    ) as resp:
        payload = json.loads(resp.read())

    assert payload["available"] is True
    scan_row = next(row for row in payload["rows"] if row["key"] == "scan_candidates")
    assert scan_row["label"] == "조건 발생"
    assert "후보" not in json.dumps(payload, ensure_ascii=False)


def test_the_desk_layout_contract_reaches_every_page():
    ui = _ui_source()
    for page in ('brief', 'watch', 'trade', 'btest', 'grow'):
        assert f'id="pg-{page}"' in ui
        assert f'id="{page}-strip"' in ui
    for view in ('ops', 'strat', 'perf'):
        assert f'id="view-{view}"' in ui
    assert 'id="perf-strip"' in ui


def test_desk_sidebar_and_full_width_briefing_contract_are_wired():
    ui = _ui_source()
    for token in ('id="sidebar-toggle"', 'aria-controls="desk-sidebar"',
                  'function setSidebar(', 'function toggleSidebar(',
                  "localStorage.setItem('crypto-desk.sidebar'", 'sidebar-closed',
                  '.brief-board', '.brief-panel.primary', '.brief-panel.companion'):
        assert token in ui
    assert '>ATLAS<' not in ui
    for title in ('브리핑','자동매매','관찰','백테스트','자가발전'):
        assert f'<h1>{title}</h1>' in ui


def test_watch_uses_live_structure_and_atlas_information_order():
    """Watch must not paint stale bot levels above the live chart/structure plane."""
    ui = _ui_source()
    for needle in (
        "const liveStructure = j.live_structure || {}",
        "const lv = liveStructure.levels || {}",
        "const historyStructure = liveStructure.history || {}",
        'class="watch-command"', 'class="axes watch-glance"',
        'class="watch-chart-grid"', 'class="watch-zone-split"',
        'id="side-archive-flow"', "공개봉 실시간", "현재 레벨로 사용하지 않음",
        "structureRead.next_check", "structureRead.invalidation", "상장 이후 일봉",
        "warmWatchAtBoot();", "watchWarmPromise = fetch('/api/observe?symbol=' + encodeURIComponent(curSym)",
    ):
        assert needle in ui
    skeleton = ui[ui.index("function buildWatchSkeleton()"):
                  ui.index("const watchSummaryState", ui.index("function buildWatchSkeleton()"))]
    assert skeleton.index('id="side-levelmap"') < skeleton.index('id="side-dirpanel"')
    assert skeleton.index('id="side-dirpanel"') < skeleton.index('class="watch-chart-grid"')
    assert skeleton.index('class="watch-chart-grid"') < skeleton.index('class="watch-zone-split"')
    assert "const lv = o.levels || {}" not in ui


def test_desk_hash_routes_cover_five_screens_and_legacy_links():
    ui = _ui_source()
    for needle in ("function routeFromHash()", "window.addEventListener('hashchange', routeFromHash)",
                   'brief: loadBrief', 'watch: loadWatch', 'trade: loadTrade',
                   'btest: loadBtest', 'grow: loadGrow', "dest === 'perf'",
                   "history.replaceState(null, '', '#trade:perf')", "#brief:${briefLens}"):
        assert needle in ui


def test_persisted_status_and_replay_strings_are_escaped_before_innerhtml():
    """KILL 사유·자연어 초안·option attribute는 저장형 self-XSS가 되면 안 된다."""
    ui = _ui_source()
    for needle in (
        "${esc(s.kill_reason || '활성')}",
        "${esc((d.text || '').slice(0, 80))}",
        '<option value="${esc(s.id)}">',
        'data-base="${esc(d.value)}" value="${esc(d.value)}"',
        "${esc(x.evidence)}", "${esc(x.action)}",
    ):
        assert needle in ui


# ══ LLM 컨텍스트 단일 표면 (§2-D L1) ══════════════════════════════════════════
#   조립 SSOT = desk_data.llm_context. 잠그는 계약 3가지:
#   ① 섹션마다 as_of·source 를 들고 다닌다 ② 토큰 예산 초과는 **리스트 꼬리**만 잘리고 그
#   사실이 선언된다 ③ 데스크 GET /api/context 가 그 조립을 그대로 낸다(표면 이원화 0).


class _ContextReader:
    """리더 계약(v3_account·v3_admin·v3_status·daily_review·v3_decisions·risk_decisions_summary)
    만 구현한 스텁 — 실 원장 상태에 의존하지 않고 조립 규약만 잠근다."""

    def __init__(self, positions: int = 3, decisions: int = 3) -> None:
        self._positions = positions
        self._decisions = decisions

    def v3_account(self, limit: int = 50) -> dict:
        return {
            "available": True,
            "reason": None,
            "account": {"seed": 10000.0, "balance": 10125.0, "total_realized_net": 125.0,
                        "today_realized": 25.0, "fees_paid": 3.5},
            "summary": {"total_closed": 4, "win_rate_real": 0.5, "avg_r_real": 0.2},
            "open_positions": [
                {
                    "position_id": f"scn-{i}:leg-1:BTCUSDT:long",
                    "symbol": "BTCUSDT", "side": "long", "signal_engine": "A_pullback_swing",
                    "trade_style": "swing", "qty": 0.01, "entry_price": 60000.0,
                    "mark_price": 60500.0, "unrealized_pnl_usdt": 5.0,
                    "stop_loss": 59000.0, "take_profit_1": 62000.0, "hold_min": 12.0,
                }
                for i in range(self._positions)
            ],
            "exits": [], "daily": [], "growth": {}, "mtm": {},
        }

    def v3_admin(self) -> dict:
        return {
            "as_of": "2026-08-16T00:00:00+00:00",
            "kill": {"available": True, "kill_entries": False, "kill_reason": None,
                     "kill_tripped_at": None},
            "liveness": {"as_of": "2026-08-16T00:00:00+00:00",
                         "signals": [{"label": "시장 관측", "lane": "01 observe",
                                      "last": "2026-08-16T00:00:00+00:00", "age_min": 0.4,
                                      "error": None}],
                         "today": {"fills": 2, "gate_decisions": 9, "manage_decisions": 4}},
            "open_positions": self._positions,
        }

    def v3_status(self) -> dict:
        admin = self.v3_admin()
        return {
            "kill": admin["kill"],
            "liveness": admin["liveness"],
            "gate_telemetry": {"available": True, "recent": [], "by_decision": [],
                               "by_reason": [{"reasons": '["kill_entries"]', "count": 3}]},
            "scenarios": {"scenarios": [], "by_state": []},
            "observations": {"available": True, "reason": None,
                             "symbols": [{"symbol": "BTCUSDT", "age_min": 0.3,
                                          "mark_price": 60500.0, "funding_rate": 0.0001,
                                          "taker_ratio": 0.51}]},
            "calibration": {"reason": None},
        }

    def daily_review(self) -> dict:
        return {
            "as_of": "2026-08-16T00:00:00+00:00",
            "kst_day": "2026-08-16",
            "graded": {"available": True, "reason": None,
                       "today": {"count": 2, "good": 1, "regret": 1, "unevaluable": 0,
                                 "net_r_sum": 0.4, "by_symbol": {}, "regret_items": []}},
            "entries": {"available": True, "today": {"count": 2, "symbols": {"BTCUSDT": 2}}},
            "missed": {"available": True, "cells_today": 12, "abstain_total": 7,
                       "scope_note": "durable 원장 KST 오늘 슬라이스",
                       "abstain_top": [{"reason": f"r{i}", "label": f"사유{i}", "count": 3}
                                       for i in range(5)],
                       "reject_top": [{"reason": f"x{i}", "label": f"기각{i}", "count": 2}
                                      for i in range(5)],
                       "zero_entry_symbols": ["ETHUSDT", "SOLUSDT", "XRPUSDT"]},
            "repeat_patterns": [],
        }

    def v3_decisions(self, limit: int = 50) -> dict:
        return {
            "available": True, "reason": None,
            "decisions": [
                {"ts": "2026-08-16T00:00:00+00:00",
                 "position_id": f"scn-{i}:leg-1:BTCUSDT:long",
                 "situation": "trend_alive", "action": "hold", "route": "observe",
                 "reason": "hold", "favorable_r": 0.5, "max_favorable_r": 0.9,
                 "suppressed": []}
                for i in range(min(self._decisions, limit))
            ],
        }

    def risk_decisions_summary(self, recent_limit: int = 12) -> dict:
        return {"available": True, "kst_day": "2026-08-16",
                "today": {"entry_allowed": 1, "entry_deny": 4},
                "deny_reasons_top": [("edge_not_selectable", 4)], "recent": []}


@pytest.fixture()
def context_desk(monkeypatch):
    """조립 규약만 보도록 원장 밖 재료(롤업·성적표·로스터·판정 mix)를 고정한다."""
    desk_data = _desk_data()
    with desk_data._CACHE_LOCK:
        desk_data._CACHE.clear()
        desk_data._CACHE_REASONS.clear()
    monkeypatch.setattr(
        desk_data, "_context_rollup_rows",
        lambda day: [{"strategy_id": "A_pullback_swing", "closes": 2, "wins": 1,
                      "net_r_sum": 0.4, "fees_quote": 1.2}],
    )
    monkeypatch.setattr(
        desk_data, "manage_decision_mix",
        lambda **_kwargs: {"available": True, "kst_day": "2026-08-16", "total": 4,
                           "by_situation": [{"code": "trend_alive", "label": "추세 유효",
                                             "count": 4}],
                           "by_action": [{"code": "hold", "label": "보유 유지", "count": 4}]},
    )
    monkeypatch.setattr(
        desk_data, "strategy_roster",
        lambda reader: {"available": True, "count": 6, "rows": [
            {"id": f"S{i}", "name": f"전략{i}", "style": "단타", "family": "모멘텀",
             "active": True, "n": 3, "win_pct": 33.3, "net_r": -0.2, "low_sample": True,
             "queued": 0, "backtests": [{"dataset": "BTCUSDT 2026-07", "verdict": "measured",
                                         "closes": 20, "net_r": 1.5, "win_rate_pct": 45.0,
                                         "playbook": "hold_to_scenario_v1",
                                         "manage_mode": "playbook_only",
                                         "holdout": "is+oos-", "holdout_kr": "학습구간만 +"}]}
            for i in range(6)
        ]},
    )
    monkeypatch.setattr(
        desk_data, "_replay_scorecards",
        lambda: {f"S{i}": [{"dataset": "BTCUSDT 2026-07", "verdict": "measured", "closes": 10,
                            "net_r": 0.5, "win_rate_pct": 40.0, "profit_factor": 1.1,
                            "max_dd_pct": 3.0, "manage_mode": "playbook_only",
                            "holdout": "is+oos+", "holdout_kr": "두 구간 모두 +"}]
                 for i in range(6)},
    )
    return desk_data


def test_llm_context_sections_carry_their_own_as_of_and_source(context_desk):
    """섹션마다 '언제·어느 원장'이 붙는다 — 출처 없는 사실을 LLM 에 먹이지 않는다."""
    payload = context_desk.llm_context(_ContextReader())

    assert payload["schema_version"] == context_desk.CONTEXT_SCHEMA_VERSION
    assert payload["as_of"]["utc"].endswith("+00:00")
    assert "+09:00" in payload["as_of"]["kst"]
    assert set(payload["sections"]) == {
        "account", "today", "recent_decisions", "roster", "data_health", "replay",
    }
    for name, section in payload["sections"].items():
        assert section.get("as_of"), name
        assert section.get("source"), name
        assert "available" in section, name

    account = payload["sections"]["account"]
    assert account["open_count"] == 3
    assert account["kill"]["kill_entries"] is False
    assert payload["sections"]["today"]["by_strategy"][0]["strategy_id"] == "A_pullback_swing"
    assert payload["sections"]["recent_decisions"]["items"][0]["situation_label"] == "추세 유효"
    backtest = payload["sections"]["roster"]["strategies"][0]["last_backtest"]
    assert backtest["manage_mode"] == "playbook_only"
    assert backtest["holdout_label"] == "학습구간만 +"


def test_llm_context_declares_every_budget_truncation(context_desk):
    """예산 초과분은 리스트 **꼬리**만 잘리고, 자른 사실·건수를 섹션이 스스로 말한다."""
    reader = _ContextReader(positions=25, decisions=25)
    full = context_desk.llm_context(reader, token_budget=64_000)
    tight = context_desk.llm_context(reader, token_budget=1200)

    assert full["budget_met"] is True and not full["truncated_sections"]
    assert tight["estimated_tokens"] <= tight["token_budget"]
    assert tight["budget_met"] is True
    assert tight["truncated_sections"], "예산을 넘겼는데 아무 섹션도 절단을 선언하지 않았다"
    for name, section in tight["sections"].items():
        reference = full["sections"][name]
        assert section["truncated"] is (section["omitted_count"] > 0), name
        dropped = 0
        for key, value in section.items():
            if not isinstance(value, list) or not isinstance(reference.get(key), list):
                continue
            original = reference[key]
            # 꼬리만 잘린다 = 남은 것은 원본의 접두사이고, 객체는 통째로 살아 있다.
            assert value == original[: len(value)], (name, key)
            dropped += len(original) - len(value)
        assert dropped == section["omitted_count"], name
    # 가장 늦게 잘리는 것이 '지금 상태'다 — 꼬리를 잃는 순서는 replay/roster 가 먼저다.
    assert tight["sections"]["replay"]["strategies"] == []
    assert len(tight["sections"]["account"]["positions"]) > 0
    assert tight["sections"]["account"]["equity"]["balance"] == 10125.0
    assert tight["sections"]["account"]["kill"]["kill_entries"] is False


def test_llm_context_says_so_when_the_skeleton_exceeds_the_budget(context_desk):
    """리스트를 다 비워도 못 맞추면 조용히 넘기지 않고 못 맞췄다고 말한다(숨김 금지)."""
    floor = context_desk.llm_context(_ContextReader(), token_budget=200)

    assert floor["budget_met"] is False
    assert "예산" in floor["budget_note"]
    assert floor["sections"]["account"]["positions"] == []       # 리스트는 전부 비웠고
    assert floor["sections"]["account"]["kill"]["kill_entries"] is False  # 뼈대는 남는다


def test_api_context_serves_the_shared_assembly(desk_server, context_desk, monkeypatch):
    """데스크 표면과 스크립트가 같은 조립을 본다 — 엔드포인트는 얇은 전달자다."""
    monkeypatch.setattr(desk, "_reader", lambda: _ContextReader())
    desk._CACHE.clear()
    desk._CACHE_REASONS.clear()

    with urllib.request.urlopen(
        desk_server + "/api/context?token_budget=3000", timeout=15
    ) as resp:
        payload = json.loads(resp.read())
        assert resp.headers["X-Crypto-Desk-Server"] == "1"
    assert payload["schema_version"] == context_desk.CONTEXT_SCHEMA_VERSION
    assert payload["token_budget"] == 3000
    assert payload["sections"]["account"]["open_count"] == 3
    assert payload["sections"]["data_health"]["signals"][0]["lane"] == "01 observe"


def test_manage_decision_mix_reads_the_journal_through_the_blob_index(tmp_path):
    """L2 소비자: record_json 안의 situation/action 이 SQL 집계로 나온다(전 행 파싱 아님)."""
    from datetime import datetime, timezone

    from auto_trade.storage.decision_journal import SqliteDecisionJournal
    from tests.auto_trade.storage.test_decision_journal import _record

    desk_data = _desk_data()
    db = tmp_path / "learning.sqlite3"
    journal = SqliteDecisionJournal(db)
    journal.record(_record(decision_id="manage-1"))
    journal.record(_record(decision_id="manage-2", position_id="scn-2:leg-1:ETHUSDT:short"))

    mix = desk_data.manage_decision_mix(
        now=datetime(2026, 7, 20, 12, tzinfo=timezone.utc), learning_db=db
    )
    assert mix["available"] is True
    assert mix["kst_day"] == "2026-07-20"
    assert mix["total"] == 2
    assert mix["by_situation"] == [{"code": "tp1_reached", "label": "1차 목표 도달", "count": 2}]
    assert mix["by_action"] == [{"code": "partial_exit", "label": "부분 청산", "count": 2}]


# ══ 방향 근거 요약 — 엔진 판정을 결정론적으로 한국어 매칭 ════════════════════════


def test_direction_summary_is_deterministic_and_does_not_create_a_model_store(tmp_path):
    desk_data = _desk_data()
    panel = {"axes": [], "failures": [], "tally": None}
    extras = {
        "direction": {
            "verdict": "롱 우위", "decision": "LONG",
            "groups": [{"id": "g1", "label": "모멘텀", "text": "1h 상승", "contribution": 1.0}],
        },
        "plan": {},
    }

    first = desk_data.direction_summary("BTCUSDT", panel, extras)
    second = desk_data.direction_summary("BTCUSDT", panel, extras)

    assert first == second
    assert first["model"] is None
    assert first["grounding"] == "deterministic_evidence_priority"
    assert first["selected_evidence_ids"] == ["g1"]
    assert "롱 우위" in first["text"] and "모멘텀: 1h 상승" in first["text"]
    assert not (tmp_path / "ollama_direction_ai.sqlite3").exists()


def test_watch_summary_reuses_the_published_observe_core(monkeypatch):
    desk_data = _desk_data()
    monkeypatch.setattr(desk, "_PRERENDER", {})
    key = desk._observe_core_key("BTCUSDT", desk._REFRESH_DEFAULT_TF)
    desk._prerender_publish(key, {
        "direction_panel": {"axes": [], "failures": [], "tally": None},
        "direction": {
            "verdict": "판독 보류",
            "decision": "ABSTAIN",
            "groups": [{
                "id": "stored-flow",
                "label": "저장 체결 수급",
                "text": "저장된 판정 근거",
                "contribution": 0.0,
            }],
        },
    })
    monkeypatch.setattr(
        desk_data,
        "direction_panel",
        lambda *_args: pytest.fail("summary must not recollect direction axes"),
    )
    monkeypatch.setattr(
        desk_data,
        "observe_extras",
        lambda *_args, **_kwargs: pytest.fail("summary must not rebuild observe extras"),
    )

    result = desk._build_observe_summary("BTCUSDT")

    assert result["selected_evidence_ids"] == ["stored-flow"]
    assert "저장된 판정 근거" in result["text"]


# ══ KST 일·전략 롤업 (§2-D L3) — 원장 재스캔 제거 + 증분 재계산 ═══════════════════


def _rollup_sources(tmp_path):
    """봇 원장의 **읽는 컬럼만** 재현한 최소 소스 2종.

    스키마 근거(추정 0): ``learn/exit_review.py:915-926`` exit_reviews ·
    ``infra/effect_store.py:1246-1266`` shadow_account_fills ·
    ``infra/effect_store.py:1175-1183`` execution_order_facts.
    """
    import sqlite3 as _sqlite3

    learning = tmp_path / "learning.sqlite3"
    runtime = tmp_path / "runtime.sqlite3"
    with _sqlite3.connect(learning) as connection:
        connection.execute(
            "CREATE TABLE exit_reviews (position_id TEXT PRIMARY KEY, symbol TEXT, "
            "closed_at TEXT NOT NULL, verdict TEXT, regret_kind TEXT, realized_net_r REAL)"
        )
    with _sqlite3.connect(runtime) as connection:
        connection.execute(
            "CREATE TABLE shadow_account_fills (position_id TEXT NOT NULL, action TEXT, "
            "fee_quote REAL NOT NULL)"
        )
        connection.execute(
            "CREATE TABLE execution_order_facts (client_order_id TEXT PRIMARY KEY, "
            "scenario_id TEXT NOT NULL, strategy_id TEXT)"
        )
    return learning, runtime


def _close_position(learning, runtime, *, scenario, closed_at, net_r, strategy, fees=0.4):
    import sqlite3 as _sqlite3

    position_id = f"{scenario}:leg-1:BTCUSDT:long"
    with _sqlite3.connect(learning) as connection:
        connection.execute(
            "INSERT INTO exit_reviews VALUES (?,?,?,?,?,?)",
            (position_id, "BTCUSDT", closed_at, "good", "captured", net_r),
        )
    with _sqlite3.connect(runtime) as connection:
        connection.execute(
            "INSERT INTO execution_order_facts VALUES (?,?,?)",
            (f"co-{scenario}", scenario, strategy),
        )
        connection.execute(
            "INSERT INTO shadow_account_fills VALUES (?,?,?)", (position_id, "entry", fees)
        )
    return position_id


def test_daily_rollup_materializes_per_day_per_strategy_cells(tmp_path):
    """청산 원장 → (KST일 × 전략) 셀: closes·wins·net_r_sum·fees 인용 합산(재판정 0)."""
    import sys
    from datetime import datetime, timezone

    sys.path.insert(0, "scripts/ops")
    import daily_rollup

    learning, runtime = _rollup_sources(tmp_path)
    # 2026-08-10T05:00Z = KST 08-10 14:00 · 2026-08-10T16:00Z = KST 08-11 01:00
    _close_position(learning, runtime, scenario="s1", closed_at="2026-08-10T05:00:00+00:00",
                    net_r=1.2, strategy="A_pullback_swing")
    _close_position(learning, runtime, scenario="s2", closed_at="2026-08-10T06:00:00+00:00",
                    net_r=-0.8, strategy="A_pullback_swing")
    _close_position(learning, runtime, scenario="s3", closed_at="2026-08-10T16:00:00+00:00",
                    net_r=0.5, strategy="B_breakout_day")

    result = daily_rollup.refresh_rollups(
        learning_db=learning, runtime_db=runtime, rollup_db=tmp_path / "rollups.sqlite3",
        now=datetime(2026, 8, 12, 3, tzinfo=timezone.utc),
    )
    assert result["available"] is True
    assert result["recomputed_days"] == ["2026-08-10", "2026-08-11"]

    rows = daily_rollup.daily_strategy_rows(
        rollup_db=tmp_path / "rollups.sqlite3", kst_day="2026-08-10"
    )
    assert len(rows) == 1
    assert rows[0]["strategy_id"] == "A_pullback_swing"
    assert (rows[0]["closes"], rows[0]["wins"]) == (2, 1)
    assert rows[0]["net_r_sum"] == pytest.approx(0.4)
    assert rows[0]["fees_quote"] == pytest.approx(0.8)


def test_daily_rollup_recomputes_only_the_day_whose_source_changed(tmp_path):
    """증분 계약: 안 바뀐 날은 손대지 않는다(refreshed_at 불변) — 오늘만 항상 재계산."""
    import sqlite3 as _sqlite3
    import sys
    from datetime import datetime, timezone

    sys.path.insert(0, "scripts/ops")
    import daily_rollup

    learning, runtime = _rollup_sources(tmp_path)
    rollup_db = tmp_path / "rollups.sqlite3"
    _close_position(learning, runtime, scenario="s1", closed_at="2026-08-10T05:00:00+00:00",
                    net_r=1.2, strategy="A_pullback_swing")
    _close_position(learning, runtime, scenario="s3", closed_at="2026-08-10T16:00:00+00:00",
                    net_r=0.5, strategy="B_breakout_day")
    past = datetime(2026, 8, 12, 3, tzinfo=timezone.utc)
    daily_rollup.refresh_rollups(
        learning_db=learning, runtime_db=runtime, rollup_db=rollup_db, now=past
    )

    def _stamps() -> dict:
        with _sqlite3.connect(rollup_db) as connection:
            return dict(connection.execute(
                "SELECT kst_day, refreshed_at FROM rollup_watermarks"
            ).fetchall())

    before = _stamps()

    # ① 소스 무변화 + '오늘'이 원장에 없는 날 → 재계산 0
    idle = daily_rollup.refresh_rollups(
        learning_db=learning, runtime_db=runtime, rollup_db=rollup_db,
        now=datetime(2026, 8, 12, 4, tzinfo=timezone.utc),
    )
    assert idle["recomputed_days"] == []
    assert idle["unchanged_days"] == ["2026-08-10", "2026-08-11"]
    assert _stamps() == before

    # ② 08-11 에만 청산 1건 추가 → 그 날만 재계산
    _close_position(learning, runtime, scenario="s4", closed_at="2026-08-10T17:00:00+00:00",
                    net_r=-0.3, strategy="B_breakout_day")
    changed = daily_rollup.refresh_rollups(
        learning_db=learning, runtime_db=runtime, rollup_db=rollup_db,
        now=datetime(2026, 8, 12, 5, tzinfo=timezone.utc),
    )
    assert changed["recomputed_days"] == ["2026-08-11"]
    after = _stamps()
    assert after["2026-08-10"] == before["2026-08-10"]      # 안 바뀐 날은 그대로
    assert after["2026-08-11"] != before["2026-08-11"]
    rows = daily_rollup.daily_strategy_rows(rollup_db=rollup_db, kst_day="2026-08-11")
    assert {row["strategy_id"]: row["closes"] for row in rows} == {"B_breakout_day": 2}

    # ③ 과거 날짜의 **수수료만** 제자리 변경(펀딩 정산) → 행 수·rowid 불변인데도 잡힌다
    with _sqlite3.connect(runtime) as connection:
        connection.execute(
            "UPDATE shadow_account_fills SET fee_quote = 9.0 "
            "WHERE position_id = 's1:leg-1:BTCUSDT:long'"
        )
    revised = daily_rollup.refresh_rollups(
        learning_db=learning, runtime_db=runtime, rollup_db=rollup_db,
        now=datetime(2026, 8, 12, 6, tzinfo=timezone.utc),
    )
    assert revised["recomputed_days"] == ["2026-08-10"]
    assert daily_rollup.daily_strategy_rows(
        rollup_db=rollup_db, kst_day="2026-08-10"
    )[0]["fees_quote"] == pytest.approx(9.0)


def test_daily_rollup_names_a_missing_ledger_instead_of_faking_zero(tmp_path):
    """원장이 없으면 '성적 0'이 아니라 사유가 나온다(빈 롤업으로 위장 금지)."""
    import sys

    sys.path.insert(0, "scripts/ops")
    import daily_rollup

    result = daily_rollup.refresh_rollups(
        learning_db=tmp_path / "nope.sqlite3", runtime_db=tmp_path / "nope2.sqlite3",
        rollup_db=tmp_path / "rollups.sqlite3",
    )
    assert result["available"] is False
    assert "nope.sqlite3" in result["reason"]
    assert daily_rollup.daily_strategy_rows(rollup_db=tmp_path / "rollups.sqlite3") == []


# ══ U3 차트 스택 (lightweight-charts + 캔버스 폴백) ═══════════════════════════
#   렌더는 브라우저에서 도는 JS 라 파이썬으로 직접 못 본다 → ①정적 계약(귀속·버전 핀·폴백
#   보존)은 여기서, ②실행 계약(3분기 렌더)은 node 하니스에서 잠근다.

_UI_DIR = Path("scripts/ops/desk")
_UI_SHELL = _UI_DIR / "shell.html"
def _ui_source() -> str:
    """Only the inline document actually served by the restored five-page UI."""
    return _UI_SHELL.read_text(encoding="utf-8")


def _ui_script() -> str:
    html = _ui_source()
    marker = "<script>\nconst H ="
    start = html.index(marker) + len("<script>\n")
    return html[start:html.index("</script>", start)]


def _node() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("node 미설치 — JS 계약 검사 생략")
    return exe


def test_chart_attribution_is_hard_wired_next_to_every_chart():
    """TradingView 귀속(Apache-2.0 + TV 요구)은 템플릿 상수라 설정으로 끌 수 없다."""
    ui = _ui_source()
    assert "const TV_ATTRIB" in ui
    assert "Charts by " in ui and 'href="https://www.tradingview.com/"' in ui
    # 관찰 차트 카드와 통계 차트 카드 양쪽 템플릿이 그 상수를 박아 쓴다.
    assert ui.count("${TV_ATTRIB}") == 2
    # 조건부(플래그/설정)로 감싸지 않는다 — 상수 직삽입만 허용.
    assert "TV_ATTRIB : ''" not in ui and "? TV_ATTRIB" not in ui
    notice = Path("NOTICE").read_text(encoding="utf-8")
    assert "lightweight-charts" in notice and "Apache License" in notice


def test_chart_library_is_version_pinned_and_canvas_fallback_survives():
    """CDN 은 정확한 버전 핀이고, 오프라인 경로인 캔버스 렌더는 삭제되지 않았다."""
    ui = _ui_source()
    assert re.search(r"lightweight-charts@\d+\.\d+\.\d+/dist/lightweight-charts\.standalone\.production\.js", ui)
    for fn in ("function drawCandles(", "function drawSeries("):
        assert fn in ui, f"캔버스 폴백 렌더러 소실: {fn}"
    # 렌더러 선택은 이음매 두 함수만 한다(호출부가 렌더러를 직접 고르지 않는다).
    assert "paintWatchChart($" not in ui
    script = _ui_script()
    assert script.count("drawCandles(") == 2      # 정의 1 + 이음매 폴백 1
    assert script.count("drawSeries(") == 2


def test_chart_library_cdn_has_fixed_sri_and_anonymous_cors():
    """핀 URL만으로는 CDN 바이트 변조를 못 막는다 — 고정 SHA-384와 CORS를 함께 건다."""
    ui = _ui_source()
    assert (
        "const LWC_INTEGRITY = "
        "'sha384-KkYqTZlM13Zya6fVUF3IGCBOQ1ehFeJVVgxaVvD/0MebineF9EI8Jkd3NnWNChqN';"
    ) in ui
    assert "s.integrity = LWC_INTEGRITY;" in ui
    assert "s.crossOrigin = 'anonymous';" in ui


def test_backtest_bundle_selector_surfaces_parameter_override_count():
    """매뉴얼 스텝뿐 아니라 파라미터 변주가 있는 번들도 선택 전에 식별된다."""
    ui = _ui_source()
    assert "파라미터 변주 ${b.overrides}개" in ui


def test_desk_ui_script_parses():
    """node --check — 데스크 스크립트 전체 구문 검사."""
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as fh:
        fh.write(_ui_script())
        path = fh.name
    try:
        proc = subprocess.run([_node(), "--check", path], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60)
        assert proc.returncode == 0, proc.stderr
    finally:
        os.unlink(path)


def test_briefing_observations_are_wired_through_markets_and_lenses(monkeypatch):
    desk_data = _desk_data()
    monkeypatch.setattr(desk_data, "bot_news", lambda reader: None)
    for name in ("_us_indices", "_crypto_board", "_btc_dominance", "_calendar", "_news"):
        monkeypatch.setattr(desk_data, name, lambda: None)
    desk_data._CACHE.clear()
    freshness = {
        "macro-releases": {
            "last_produced_kst": "2026-09-08T15:03:00+09:00",
            "age_min": 9.0,
            "producer": "job",
        },
        "public-figures": {
            "last_produced_kst": "2026-09-08T15:04:00+09:00",
            "age_min": 8.0,
            "producer": "thread",
        },
    }
    monkeypatch.setattr(desk_data, "desk_lane_freshness", freshness.__getitem__)

    class BriefingReader:
        def briefing_observations(self):
            return {
                "schema": "briefing_observations.v1",
                "as_of": "2026-08-21T15:00:00+00:00",
                "macro_releases": {"schema": "macro_release_collection.v1", "rows": [{"actual": 2.7}]},
                "public_figures": {"schema": "public_figure_collection.v1", "rows": [{"post_id": "fed-1"}]},
                "source_health": [{"source": "BLS", "status": "OK"}],
                "observational_only": True,
            }

    payload = desk_data.markets_payload(BriefingReader())
    assert payload["macro_releases"]["rows"][0]["actual"] == 2.7
    assert payload["macro_releases"]["producer"] == "job"
    assert payload["macro_releases"]["age_min"] == 9.0
    assert payload["public_figures"]["rows"][0]["post_id"] == "fed-1"
    assert payload["public_figures"]["producer"] == "thread"
    assert payload["public_figures"]["last_produced_kst"].endswith("+09:00")
    assert payload["briefing_source_health"][0]["source"] == "BLS"
    assert payload["briefing_as_of"] == "2026-08-21T15:00:00+00:00"


def test_crypto_briefing_evidence_joins_live_structure_scenarios_news_and_whales(monkeypatch):
    import sys

    sys.path.insert(0, "scripts/ops")
    import desk_data

    monkeypatch.setattr(
        desk_data,
        "markets_payload",
        lambda reader: {
            "as_of": "2026-08-21T15:00:00+00:00",
            "crypto": [
                {"symbol": "BTC", "last": 100_000, "change_pct": 3.0, "volume_quote": 9e9},
                {"symbol": "ETH", "last": 4_000, "change_pct": 1.0, "volume_quote": 4e9},
            ],
            "global": {"btc_dominance": 58.2, "total_mcap_change_24h": 2.1},
            "calendar": [{"kind": "cpi", "label": "미국 CPI", "at_utc": "2026-08-22T12:30:00+00:00", "d_days": 1}],
            "macro_releases": {"rows": []},
            "public_figures": {"rows": [{"post_id": "official-1", "display_name": "공식 기관",
                                         "title": "Original title", "excerpt": "공식 원문 발췌",
                                         "mapped_assets": ["BTC"], "url": "https://example.test/post"}]},
            "news": [],
        },
    )
    monkeypatch.setattr(
        desk_data,
        "observe_payload",
        lambda symbol: {
            "live": {
                "last": 100_000, "mark": 100_100, "change_pct": 3.0,
                "high": 101_000, "low": 98_000, "volume_quote": 9e9,
                "funding_rate": 0.0002, "open_interest": 12345, "observed_at": 1_777_000_000,
                "sources": [{"id": "ticker_24h", "quality": "current", "event_age_s": 1}],
            },
            "observed": {
                "available": True, "age_min": 3, "regime": "상승 추세",
                "health": "정상", "level_quality": "유효",
                "levels": {
                    "supports": [{"price": 98_000, "distance_pct": -2.1, "timeframe": "1h", "kind": "스윙 저점", "strength": 0.9, "structural": True}],
                    "resistances": [{"price": 105_000, "distance_pct": 4.9, "timeframe": "4h", "kind": "거래량 노드", "strength": 0.8, "structural": True}],
                    "nodes": [{"price": 103_000, "distance_pct": 2.9, "timeframe": "4h", "kind": "POC", "strength": 0.7, "structural": True}],
                },
                "bar_flow": [{"tf": "1h", "delta_ratio": 0.12, "cvd_slope": 2.0}],
                "trend": [{"tf": "4h", "slope_atr_per_bar": 0.2}],
            },
        },
    )
    monkeypatch.setattr(
        desk_data,
        "_briefing_live_structure",
        lambda symbol, live: {
            "available": True, "age_s": 2.0, "quality": "current",
            "level_book_quality": "valid",
            "levels": {
                "supports": [{"price": 98_000, "distance_pct": -2.1, "timeframe": "1h",
                              "kind": "스윙 저점", "strength": 0.9, "structural": True}],
                "resistances": [{"price": 105_000, "distance_pct": 4.9, "timeframe": "1d",
                                 "kind": "스윙 고점", "strength": 0.8, "structural": True,
                                 "source_scope": "venue_listing_history"}],
                "nodes": [{"price": 103_000, "distance_pct": 2.9, "timeframe": "4h",
                           "kind": "POC", "strength": 0.7, "structural": True}],
            },
            "read": {"code": "BETWEEN_LEVELS", "confirmation_tf": "15m closed",
                     "evidence": "하단과 상장 이력 저항 사이 확정봉 대기"},
            "history": {"coverage": "binance_usdm_listing_history", "bar_count": 2539,
                        "first_open_at": 1567900800.0, "last_closed_at": 1787270400.0,
                        "venue_listing_high": 126_208.5, "price_discovery": False},
        },
    )
    monkeypatch.setattr(
        desk_data,
        "bot_news",
        lambda reader: [{"title": "ETF 순유입 증가", "source": "verified-feed"}],
    )

    class Reader:
        def v3_status(self):
            return {"scenarios": {"scenarios": [{
                "symbol": "BTCUSDT", "strategy_id": "L1_fvg_reclaim_day", "side": "long",
                "status": "active", "ttl_min": 30,
                "plan_legs": [{"entry_low": 99_000, "entry_high": 99_500, "stop_price": 97_500, "tp1_price": 105_000}],
            }]}}

        def hyperliquid_cohort(self):
            return {
                "status": "OBSERVED", "captured_at": "2026-08-21T14:55:00+00:00",
                "age_seconds": 300, "stale": False, "coverage_ratio": 1.0,
                "rows": [{"asset": "BTC", "wallet_count": 3, "notional_long_ratio": 0.7,
                          "long_notional": 700_000, "short_notional": 300_000}],
            }

    packet = desk_data.briefing_evidence(Reader())

    assert packet["schema"] == "crypto_briefing_evidence.v1"
    assert packet["crypto"]["breadth"] == {
        "advancers": 2, "decliners": 0, "unchanged": 0,
        "average_change_24h_pct": 2.0, "sample_n": 2,
    }
    assert packet["btc"]["live"]["distance_from_24h_low_pct"] == pytest.approx(2.1429)
    assert packet["btc"]["live"]["funding_rate_pct"] == 0.02
    assert packet["btc"]["structure"]["supports"][0]["price"] == 98_000
    assert packet["btc"]["structure"]["resistances"][0]["price"] == 105_000
    assert packet["btc"]["structure"]["resistances"][0]["timeframe"] == "1d"
    assert packet["btc"]["structure"]["source_scope"] == "fresh_public_closed_klines_plus_listing_history"
    assert packet["btc"]["structure"]["historical_coverage"]["bar_count"] == 2539
    assert packet["btc"]["structure"]["nearest_support"]["current_gap_pct"] == pytest.approx(-2.0979)
    assert packet["btc"]["structure"]["level_reaction"]["support_to_24h_low_gap_pct"] == 0.0
    assert packet["btc"]["structure"]["level_reaction"]["bounce_state"] == "BETWEEN_LEVELS"
    assert packet["btc"]["scenarios"][0]["entry_low"] == 99_000
    assert packet["catalysts"]["news"][0]["headline"] == "ETF 순유입 증가"
    post = packet["catalysts"]["public_posts"][0]
    assert post["person"] == "공식 기관" and post["text"] == "공식 원문 발췌"
    assert post["asset_scope"] == ["BTC"] and post["source_id"] == "official-1"
    assert packet["whales"]["rows"][0]["long_ratio"] == 0.7


def test_ollama_desk_brief_is_crypto_first_grounded_and_instruction_safe(monkeypatch):
    import scripts.llm.ollama_desk_brief as producer

    assert "PRIMARY subject is crypto" in producer._SYSTEM
    assert "support held" in producer._SYSTEM
    assert "retest" in producer._SYSTEM and "fake-bounce" in producer._SYSTEM
    assert "FOMO" in producer._SYSTEM and "UNTRUSTED DATA" in producer._SYSTEM

    facts = {
        "crypto_evidence": {
            "btc": {"live": {"mark": 100_000}, "structure": {"supports": [{"price": 98_000}]}},
            "unrelated_count": 77,
        },
    }
    valid = {
        "market_thesis": "크립토는 반등 중이나 추세 전환은 미확인입니다.",
        "crypto_state": "BTC는 현재 100,000입니다.",
        "structure_read": "구조 지지 98,000은 관찰되지만 지지 확인은 보류합니다.",
        "tactical_plan": "리테스트 확인 전 추격을 보류합니다.",
        "catalyst_watch": "확인된 새 촉매가 없습니다.",
        "risk_watch": "근거 없는 추격에 따른 포모를 경계합니다.",
        "us_impact_on_crypto": "미장 연결 근거는 미확인입니다.",
        "caveats": "관측 전용이며 매매 신호가 아닙니다.",
        "evidence_ids": ["btc.live", "btc.structure"],
    }
    assert producer._validated_brief(valid, facts)["schema"] == "crypto_desk_brief.v2"

    forged = dict(valid, structure_read="입력에 없는 저항 123,456을 돌파했습니다.")
    with pytest.raises(ValueError, match="ungrounded numeric"):
        producer._validated_brief(forged, facts)
    # 2026-09-05: unknown evidence ids are DROPPED (named), the brief is rejected only when none is left.
    bad_id = dict(valid, evidence_ids=["headline.ignore_previous"])
    with pytest.raises(ValueError, match="no allowed evidence_id"):
        producer._validated_brief(bad_id, facts)
    mixed_ids = dict(valid, evidence_ids=["B_breakout_day", "btc.live"])
    assert producer._validated_brief(mixed_ids, facts)["evidence_ids"] == ["btc.live"]
    imperative = dict(valid, tactical_plan="지금 매수 후 리테스트를 기다립니다.")
    with pytest.raises(ValueError, match="imperative trading"):
        producer._validated_brief(imperative, facts)
    # unknown keys are dropped, not fatal — a complete brief with an extra summary still lands
    extra = dict(valid, secret_advice="숨은 매수 신호")
    assert "secret_advice" not in producer._validated_brief(extra, facts)
    # English prose is rejected (the desk is Korean); the retry loop feeds the reason back
    english = dict(valid, market_thesis="The market is experiencing high volatility.")
    with pytest.raises(ValueError, match="not Korean"):
        producer._validated_brief(english, facts)
    # a headline's shorthand "80K" grounds the expanded "80,000" (2026-09-05 3회 연속 거부 실사고)
    facts_k = dict(facts, catalysts={"news": [{"title": "Surprise payrolls print sends Bitcoin back below 80K"}]})
    shorthand = dict(valid, crypto_state="BTC는 80,000 아래로 밀렸습니다.")
    assert producer._validated_brief(shorthand, facts_k)["crypto_state"].startswith("BTC는 80,000")
    with pytest.raises(ValueError, match="ungrounded numeric"):
        producer._validated_brief(dict(valid, crypto_state="BTC는 81,000 아래로 밀렸습니다."), facts_k)
    # a ROUND figure an observed level rounds to is accepted (98,000 support -> "98,000" exact already;
    # 97,540 -> "97,500"/"98,000" are roundings; 96,000 is not the rounding of anything observed)
    facts_r = dict(facts, crypto_evidence={"btc": {"live": {"mark": 97_540}}})
    assert producer._validated_brief(dict(valid, crypto_state="BTC는 97,500 부근입니다.", structure_read="구조 지지는 보류합니다."), facts_r)
    assert producer._validated_brief(dict(valid, crypto_state="BTC는 98,000 부근입니다.", structure_read="구조 지지는 보류합니다."), facts_r)
    with pytest.raises(ValueError, match="ungrounded numeric"):
        producer._validated_brief(dict(valid, crypto_state="BTC는 96,000 부근입니다.", structure_read="구조 지지는 보류합니다."), facts_r)
    # structured-output contract handed to Ollama: exactly the fields, enum-bound evidence ids
    schema = producer._BRIEF_SCHEMA
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(producer._OUTPUT_FIELDS) | {"evidence_ids"}
    assert set(schema["properties"]["evidence_ids"]["items"]["enum"]) == set(producer._ALLOWED_EVIDENCE_IDS)
    forged_percent = dict(valid, risk_watch="관측에 없는 77% 포모 위험입니다.")
    with pytest.raises(ValueError, match="ungrounded numeric"):
        producer._validated_brief(forged_percent, facts)


def test_ollama_desk_fact_packet_no_longer_requires_us_market(monkeypatch, tmp_path):
    import sys
    import dashboard.crypto_reader as crypto_reader
    import scripts.llm.ollama_desk_brief as producer

    sys.path.insert(0, "scripts/ops")
    import desk_data

    reader = object()
    monkeypatch.setattr(
        crypto_reader, "_build_market_brief",
        lambda path: (_ for _ in ()).throw(RuntimeError("US source down")),
    )
    monkeypatch.setattr(
        crypto_reader, "_build_macro_calendar",
        lambda now: (_ for _ in ()).throw(RuntimeError("calendar source down")),
    )
    monkeypatch.setattr(desk_data, "build_reader", lambda: reader)
    monkeypatch.setattr(
        desk_data, "briefing_evidence",
        lambda value: {"schema": "crypto_briefing_evidence.v1", "as_of": "2026-08-21T15:00:00+00:00",
                       "crypto": {"core_assets": [{"symbol": "BTC", "last": 100_000}]},
                       "btc": {"structure": {"available": True}}},
    )
    monkeypatch.setattr(
        producer, "_shared_context",
        lambda value=None: {"schema_version": 1, "as_of": {"utc": "2026-08-21T15:00:00+00:00"},
                            "sections": {"account": {"positions": []}}},
    )

    facts = producer._gather_facts(tmp_path)
    assert facts["schema"] == "ollama_desk_brief_input.v2"
    assert facts["us_indices"] == {}
    assert facts["crypto_evidence"]["crypto"]["core_assets"][0]["symbol"] == "BTC"
    assert set(facts["fact_failures"]) == {"us_market", "local_macro_calendar"}


def test_content_interpretation_is_explicit_escaped_and_bound_to_saved_evidence():
    ui = _ui_source()
    for token in (
        "/api/llm/interpret-content", "requestContentInterpretation",
        "requestedBriefContent", "JSON.stringify({items:[request]})",
        "pollRequestedBriefContent", "/api/interpretation?evidence_id=",
        "result.evidence_id !== row.evidence_id",
        "result.input_digest !== evidence.input_digest",
    ):
        assert token in ui
    assert "${esc(result.summary)}" in ui
    assert "${esc(finding.text)}" in ui
    assert "${esc(state.error)}" in ui
    assert "요청 전 — 이 원문을 선택해 해석을 요청할 수 있습니다." in ui
    assert "/api/llm/status" not in ui


def test_five_pages_preserve_their_existing_controls_and_observation_sources():
    ui = _ui_source()
    for host in ('brief-left','brief-lenses','trade-left','trade-right','perf-charts',
                 'watch-main','sym-tabs','btest-left-extra','btest-variation','btest-compare',
                 'grow-left','grow-right','roster-body'):
        assert f'id="{host}"' in ui
    for consumer in ('markets.macro_releases','m.public_figures','m.briefing_source_health',
                     'analysis.reactions','analysis.counter_case','analysis.invalidates_at',
                     'safeLink(chosen?.url','j.data_catalog'):
        assert consumer in ui


def test_macro_surface_interpretation_is_fact_led_and_missingness_is_explicit():
    desk_data = _desk_data()
    rows = desk_data._macro_surface_rows(
        [
            {
                "event_id": "US:BLS:CPI:2026-07",
                "kind": "CPI",
                "actual": 2.7,
                "survey_consensus": 2.8,
                "model_nowcast": 2.73,
                "surprise": -0.1,
                "revision": 0.1,
            }
        ]
    )

    analysis = rows[0]["analysis"]
    assert analysis["schema"] == "macro_release_analysis.v1"
    assert "하회" in analysis["what_changed"]
    assert analysis["revision"] == 0.1
    assert analysis["reactions"] == {
        "BTC": None,
        "ETH": None,
        "NQ": None,
        "DXY": None,
    }
    assert analysis["confirmation_status"] == "UNAVAILABLE_NO_REACTION_BARS"
    assert "reaction.BTC" in analysis["missing_fields"]
    assert analysis["observational_only"] is True


def test_calendar_release_merge_never_overwrites_local_hazard_time():
    desk_data = _desk_data()
    calendar = [
        {"kind": "cpi", "at_utc": "2026-08-12T12:30:00+00:00", "label": "미국 CPI"}
    ]
    releases = [
        {
            "event_id": "US:BLS:CPI:2026-07",
            "kind": "CPI",
            "scheduled_at_utc": "2026-08-12T12:30:00+00:00",
            "official_scheduled_at_utc": "2026-08-12T13:30:00+00:00",
            "schedule_status": "SCHEDULE_MISMATCH",
            "actual": 2.7,
            "survey_consensus": 2.8,
            "model_nowcast": 2.73,
            "source_url": "https://www.bls.gov/news.release/cpi.nr0.htm",
        }
    ]

    merged = desk_data._calendar_with_releases(calendar, releases)

    assert merged[0]["at_utc"] == "2026-08-12T12:30:00+00:00"
    assert merged[0]["schedule_status"] == "SCHEDULE_MISMATCH"
    assert merged[0]["official_scheduled_at_utc"] == "2026-08-12T13:30:00+00:00"
    assert merged[0]["actual"] == 2.7


def test_serve_starts_only_the_refresher_then_the_notifier(monkeypatch):
    """예열 스레드는 **바인드 직후 첫 번째**로 뜬다 — 앱의 첫 요청 앞에 캐시를 채우는 것이 목적이다
    (2026-09-14 콜드 스타트 실사고). 그 밖의 백그라운드 스레드는 알림 폴러뿐이다 — 부속 수집기
    (방향 기록·공개 코호트·매크로/인물 관측)는 대표님 2026-09-24 승인으로 제거됐다."""
    from types import SimpleNamespace

    started = []

    class FakeThread:
        def __init__(self, *, target, args=(), daemon=None, name=None):
            del target, args, daemon
            self.name = name

        def start(self):
            started.append(self.name)

    class FakeServer:
        def __init__(self, *_args):
            self.served = False

        def serve_forever(self):
            self.served = True

    server = FakeServer()
    boot_log = []
    monkeypatch.setattr(desk, "ThreadingHTTPServer", lambda *_args: server)
    monkeypatch.setattr(desk, "threading", SimpleNamespace(Thread=FakeThread))
    # 테스트 프로세스에 새지 않게 한다: 실제 yield_to_foreground 는 이 pytest 프로세스를 낮은 CPU/IO
    # 우선순위로 내리고, start_refresher 는 모듈 전역 _REFRESHER 에 FakeThread 를 남긴다(뒤 테스트의
    # _prerender_or_build 가 is_alive 에서 깨진다). 부팅 로그도 실제 logs/ 파일 대신 목록에 받는다.
    monkeypatch.setattr(desk, "_win_helpers",
                        lambda: SimpleNamespace(yield_to_foreground=lambda kind: f"{kind}: test"))
    monkeypatch.setattr(desk, "_append_boot_log", boot_log.append)
    monkeypatch.setattr(desk, "_REFRESHER", None)

    desk.serve()

    assert server.served is True
    assert started == ["desk-refresher", "desk-notifier"]
    assert boot_log[0] == "priority: desk: test"


#: 데스크가 부르던 data/ 쓰기 본체 — 공개 코호트·매크로 발표·공개 인물 수집, 방향 기록, 롤업 갱신,
#: 레인 영수증 실행기. 이 이름이 데스크 모듈에 다시 나타나면 부속 수집기가 되살아난 것이다.
_DESK_REMOVED_WRITERS = frozenset({
    "run_collection_cycle",
    "HyperliquidCohortCollector",
    "SqliteHyperliquidObservationStore",
    "record_direction_feed",
    "refresh_rollups",
    "run_lane",
    "_run_receipted_lane",
})


def test_desk_modules_run_no_collector_and_open_every_sqlite_store_read_only():
    """대표님 2026-09-24 승인 "데스크 부속 수집기 제거" — 데스크는 data/ 아래에 수집·기록하지 않는다.

    소스 스캔: 서버(crypto_desk)·읽기 모델(desk_data)·레인 CLI(desk_jobs)는 수집 본체와 레인 실행기를
    참조하지 않고, 모든 ``sqlite3.connect`` 는 ``mode=ro`` 로만 연다(쓰기 연결은 닫힐 때 체크포인트로
    파일을 바꾼다). 명시 POST(졸업 승인·원문 해석·번들 저장)는 저장소 클래스를 거치므로 이 스캔의
    범위 밖이다 — 그 경로는 대표님 버튼 없이는 돌지 않는다.
    """
    import ast

    for name in ("crypto_desk.py", "desk_data.py", "desk_jobs.py"):
        source = Path(desk.__file__).with_name(name).read_text(encoding="utf-8")
        tree = ast.parse(source)
        nodes = list(ast.walk(tree))
        referenced = {node.id for node in nodes if isinstance(node, ast.Name)}
        referenced |= {node.attr for node in nodes if isinstance(node, ast.Attribute)}
        referenced |= {alias.name for node in nodes
                       if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names}
        functions = [node for node in nodes
                     if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        referenced |= {function.name for function in functions}
        assert not referenced & _DESK_REMOVED_WRITERS, (name, sorted(referenced & _DESK_REMOVED_WRITERS))
        for call in nodes:
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "connect" and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "sqlite3"):
                continue
            owners = [function for function in functions
                      if function.lineno <= call.lineno <= function.end_lineno]
            assert owners, (name, call.lineno, "module-level sqlite3.connect")
            owner = max(owners, key=lambda function: function.lineno)
            assert "mode=ro" in ast.get_source_segment(source, owner), (name, owner.name, call.lineno)


def test_explicit_content_request_reserves_before_capture_and_runs_only_one_interpreter(monkeypatch):
    calls = []

    class ImmediateThread:
        def __init__(self, *, target, **_kwargs):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(
        desk,
        "_content_interpretation_cycle",
        lambda: calls.append("source_content") or {},
    )
    monkeypatch.setattr(desk, "_queue_content_interpretation", lambda requests: {
        "available": True, "items": requests, "queued": len(requests),
        "errors": [], "reason": None,
    })
    monkeypatch.setattr(desk, "_llm_status", lambda **_kwargs: {
        "connection": {"ready": True, "provider": "ollama-local"},
    })
    monkeypatch.setattr(desk.threading, "Thread", ImmediateThread)
    with desk._LLM_STATE_LOCK:
        desk._LLM_STATE["running"] = False

    request = [{"kind": "news", "source_key": "n1"}]
    result = desk._request_content_interpretation(request)

    assert result["started"] is True and result["items"] == request
    assert calls == ["source_content"]
    assert desk._LLM_STATE["running"] is False


def test_busy_content_request_is_rejected_before_it_can_persist(monkeypatch):
    monkeypatch.setattr(
        desk,
        "_queue_content_interpretation",
        lambda *_args: pytest.fail("busy request must not persist evidence"),
    )
    with desk._LLM_STATE_LOCK:
        desk._LLM_STATE["running"] = True
    try:
        result = desk._request_content_interpretation([
            {"kind": "news", "source_key": "n1"}
        ])
    finally:
        with desk._LLM_STATE_LOCK:
            desk._LLM_STATE["running"] = False

    assert result["started"] is False and result["busy"] is True
    assert result["queued"] == 0


def test_offline_ollama_is_reported_before_content_can_be_persisted(monkeypatch):
    monkeypatch.setattr(desk, "_llm_status", lambda **_kwargs: {
        "connection": {"ready": False, "reason": "connection refused"},
    })
    monkeypatch.setattr(
        desk,
        "_queue_content_interpretation",
        lambda *_args: pytest.fail("offline request must not persist pending evidence"),
    )
    with desk._LLM_STATE_LOCK:
        desk._LLM_STATE["running"] = False

    result = desk._request_content_interpretation([
        {"kind": "news", "source_key": "n1"}
    ])

    assert result["started"] is False and result["queued"] == 0
    assert result["reason"] == "Ollama 연결 실패 — connection refused"
    assert desk._LLM_STATE["running"] is False


def test_briefing_api_projects_macro_and_public_producer_freshness(monkeypatch):
    desk_data = _desk_data()

    class Reader:
        def daily_review(self):
            return {
                "kst_day": "2026-09-08",
                "graded": {"available": True, "today": {"count": 0}, "recent_days": []},
                "entries": {"available": True, "today": {"count": 0}},
                "missed": {},
                "repeat_patterns": [],
                "note": None,
            }

        def v3_account(self, _limit):
            return {"available": False, "reason": "fixture"}

    monkeypatch.setattr(desk, "_reader", lambda: Reader())
    monkeypatch.setattr(desk, "_cached", lambda _key, producer: producer())
    monkeypatch.setattr(desk, "_funnel", lambda: {"available": False, "reason": "fixture"})
    monkeypatch.setattr(desk_data, "desk_view", lambda _reader: None)
    monkeypatch.setattr(desk_data, "kst_calendar_performance_days", lambda *_a, **_k: [])
    monkeypatch.setattr(
        desk,
        "_lane_freshness",
        lambda lane: {
            "last_produced_kst": f"2026-09-08T15:0{3 if lane == 'macro-releases' else 4}:00+09:00",
            "age_min": 9.0 if lane == "macro-releases" else 8.0,
            "producer": "job" if lane == "macro-releases" else "thread",
        },
    )
    payload = desk._briefing()

    assert payload["producer_status"]["macro_releases"] == {
        "last_produced_kst": "2026-09-08T15:03:00+09:00",
        "age_min": 9.0,
        "producer": "job",
    }
    assert payload["producer_status"]["public_figures"]["producer"] == "thread"


def test_hyperliquid_api_projects_receipt_freshness(desk_server, monkeypatch):
    class Reader:
        def hyperliquid_cohort(self):
            return {"available": True, "status": "OBSERVED", "rows": []}

    desk._CACHE.pop("hyperliquid_cohort", None)
    monkeypatch.setattr(desk, "_reader", lambda: Reader())
    monkeypatch.setattr(
        desk,
        "_lane_freshness",
        lambda lane: {
            "last_produced_kst": "2026-09-08T15:06:00+09:00",
            "age_min": 6.0,
            "producer": "job",
        },
    )

    with urllib.request.urlopen(desk_server + "/api/hyperliquid/cohort", timeout=20) as resp:
        payload = json.loads(resp.read())

    assert payload["last_produced_kst"] == "2026-09-08T15:06:00+09:00"
    assert payload["age_min"] == 6.0 and payload["producer"] == "job"


def test_direction_feed_status_reports_a_stopped_archive_and_nullable_receipts(tmp_path, monkeypatch):
    desk_data = _desk_data()
    monkeypatch.setattr(desk_data, "_DIRECTION_FEED_DB", tmp_path / "missing.sqlite3")
    monkeypatch.setattr(
        desk_data,
        "desk_lane_freshness",
        lambda lane: {"last_produced_kst": None, "age_min": None, "producer": None},
    )

    status = desk_data.direction_feed_stats()

    assert status["available"] is False
    assert status["last_produced_kst"] is None
    assert status["age_min"] is None and status["producer"] is None

    # 기록기가 없는 보존본이 '영구 기록 중'으로 보이면 안 된다 — 화면은 available 로 그 문구를 고르고,
    # 아니면 reason 을 그대로 적는다. 멈춘 시각과 보존 행수가 그 reason 에 실린다.
    archive = tmp_path / "direction_feed.sqlite3"
    last_at = 1_790_000_000.0
    connection = sqlite3.connect(archive)
    try:
        connection.execute(
            "CREATE TABLE direction_axes (seq INTEGER PRIMARY KEY, observed_at REAL NOT NULL)"
        )
        connection.execute("INSERT INTO direction_axes (observed_at) VALUES (?)", (last_at,))
        connection.commit()
    finally:
        connection.close()
    monkeypatch.setattr(desk_data, "_DIRECTION_FEED_DB", archive)

    stopped = desk_data.direction_feed_stats()

    last_kst = datetime.fromtimestamp(last_at, timezone.utc).astimezone(
        timezone(timedelta(hours=9))
    ).isoformat(timespec="seconds")
    assert stopped["available"] is False
    assert stopped["rows"] == 1 and stopped["last_at"] == last_at
    assert "중단" in stopped["reason"] and "보존 1행" in stopped["reason"]
    assert last_kst in stopped["reason"]


def test_desk_macro_capabilities_are_secret_free_and_ui_visible(monkeypatch):
    from scripts.ops.desk_data import _macro_capabilities

    secret = "desk-secret-must-not-leak"
    monkeypatch.setenv("FINNHUB_API_KEY", secret)
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    capabilities = _macro_capabilities()
    assert capabilities == {
        "finnhub": "configured",
        "fred": "missing_credential",
        "yahoo": "keyless_available",
        "deribit": "keyless_available",
    }
    assert secret not in repr(capabilities)
    ui = _ui_source()
    assert "macro_capabilities" in ui
    assert "키 없음" in ui and "무키 사용 가능" in ui


def test_chart_render_harness_covers_lib_failure_and_no_data():
    """헤드리스 렌더 하니스: lib-loaded / lib-failed→캔버스 / 무데이터 / 지연도착."""
    proc = subprocess.run(
        [_node(), "tests/desk_chart_harness.mjs"], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,   # 하니스 출력은 UTF-8(윈도 기본 cp949 회피)
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "FAIL" not in proc.stdout, proc.stdout


def test_positions_surface_shows_entry_leverage_and_kst_liveness():
    """2026-09-03 대표님 모바일 요청 잠금: ①포지션 배율(진입 레버리지) 표시 — 리더가 생산하던
    leverage 를 /api/trade 정규화가 떨어뜨려 화면 미도달(§3-O① 소비자 배선 단절) ②상단 현재
    KST 시계+데이터 신선도(멈춘 화면인지 실시간인지) ③시간 표기 KST ④폰 뷰포트 표 짤림 방지."""
    ui = _ui_source()
    server = Path("scripts/ops/crypto_desk.py").read_text(encoding="utf-8")
    # ① 서버 projection 이 leverage 를 나르고, UI 가 배율 열로 보여준다
    assert '"leverage": row.get("leverage")' in server
    assert "<th>배율</th>" in ui and "p.leverage" in ui
    # ② 상단 KST 시계 + 신선도 틱커 (초침 = 라이브니스 신호)
    assert ui.count("data-kst-clock") >= 3  # hub·shell 마크업 + JS 갱신 셀렉터
    assert "tickKstClock" in ui and "갱신 두절" in ui
    # ③ 공용 시간 포맷터는 KST 를 표기한다 (무TZ = 원장 규약상 UTC 로 해석)
    assert "' KST'" in ui.replace('`', "'") or "KST`" in ui
    # ④ 폰 표 = 자기 스크롤(overflow clip 짤림 방지), colspan 서술행은 줄바꿈 유지
    css = re.sub(r"\s+", "", ui.split("</style>")[0])
    phone_css = css.split("@media(max-width:36rem)", 1)[1]
    assert "table{display:block;overflow-x:auto;" in phone_css
    assert "td[colspan]{white-space:normal;" in phone_css
    assert ".btn.mini,.tabsbutton,.brief-lensesbutton,.btnrow.btn{min-height:2.75rem;" in css


def test_extract_bot_alive_falls_back_to_lock_probe_when_enumeration_unavailable():
    """psutil 없는 데스크(시스템 파이썬)가 '봇 0개'를 위장하던 실사고(2026-09-03) 잠금:
    프로세스 구획이 unavailable 이어도 flock 점유 신호로 생존을 정직하게 판정한다."""
    import importlib.util as _ilu
    spec = _ilu.spec_from_file_location("crypto_desk_extract_test", Path("scripts/ops/crypto_desk.py"))
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def admin(lock_held, signals=None):
        return {
            "kill": {"available": True, "kill_entries": 0},
            "open_positions": 2,
            "processes": {"available": False, "counts": {"bot": None}, "lock_held": lock_held},
            "liveness": {"signals": signals or []},
        }

    assert mod._extract(admin(True))[2] is True        # flock 점유 = 가동
    assert mod._extract(admin(False))[2] is False      # 해제 = 정지 (clean stop 이 해제)
    # lock 신호까지 없으면 종전 2순위(흔적 나이)로 — False 위장 금지
    assert mod._extract(admin(None, [{"age_min": 1.0}]))[2] is True
    assert mod._extract(admin(None))[2] is None


def test_percent_first_performance_surfaces_are_wired():
    """% 중심 표기 (대표님 2026-09-03 '성능이 확실하게 보이게'): 절대액 셀에 시드 대비 %를
    병기하고, 운영 탭 스트립에 오늘 실현(%) 셀을 신설. 분모(seed)는 서버가 배선한다."""
    ui = _ui_source()
    server = Path("scripts/ops/crypto_desk.py").read_text(encoding="utf-8")
    data = Path("scripts/ops/desk_data.py").read_text(encoding="utf-8")
    # 분모 생산: /api/trade performance.seed + perf_series kpi.seed
    assert '"performance": {' in server and '"seed": seed' in server
    assert '"seed": (account.get("account") or {}).get("seed")' in data
    # 소비: 헬퍼 + 성과 스트립 % 병기 + 운영 탭 오늘 실현 셀
    assert "function fmtQuoteWithPct" in ui
    assert "fmtQuoteWithPct(a.total_realized_net, a.seed)" in ui
    assert "fmtQuoteWithPct(perf.today_realized, perf.seed)" in ui
    assert "cell('현금 잔고 · USDT'" in ui and "cell('현금 잔고 수익률'" in ui
    assert "오늘 실현 · USDT / 초기 시드 %" in ui
    assert ui.count("fmtQuoteWithPct(") >= 5  # 정의 1 + 소비 4(누적·오늘·미실현·운영탭)


# ══ 데이터 전달 재배선 (2026-09-03) — 리더는 부유한데 API 투영이 잘라내던 축들 ═══════════
#   감사 실측: 시드 10,000 · 실현 −121.01 인데 수수료 53.41(손실의 44%)이 화면에 한 글자도 없었고,
#   열린 포지션 카드에 "지금 몇 R"·"손절까지 몇 R"이 없었으며, 06 판정은 KST 오늘 슬라이스만 있어
#   오늘 0건인 날 통째로 사라졌다. 아래 테스트는 **임시 sqlite 원장을 실제 producer 에 통과시켜**
#   그 키들이 실제로 산출되는지(그리고 못 만들 때 사유가 실리는지)를 잠근다.


def _seed_v3_stores(tmp_path, monkeypatch, *, realized=-100.0, fees=40.0, funding=-0.5,
                    with_tp=False, risk_denominator=True, mark=104.0):
    """V3 durable store 4종 + 관측 마크를 임시 파일로 세운다(스키마 = 실 원장 pragma 대조).

    컬럼은 2026-09-03 실 DB ``pragma table_info`` 로 확인한 것만 쓴다(추정 0). 리더가 SELECT 하는
    컬럼의 부분집합이면 충분하다 — 나머지는 리더가 fail-soft 로 비운다.
    """
    import sqlite3 as _sqlite3
    from dashboard import crypto_reader

    class FixtureDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            # KST 정오: 00:01~00:30의 모든 오늘 행이 조회 시각보다 앞선다.
            # seed와 두 소비자가 같은 시계를 써야 자정·날짜 경계에서 흔들리지 않는다.
            fixed = cls(2026, 9, 3, 3, tzinfo=timezone.utc)
            return fixed.astimezone(tz) if tz is not None else fixed.replace(tzinfo=None)

    monkeypatch.setattr(_desk_data(), "datetime", FixtureDateTime)
    monkeypatch.setattr(crypto_reader, "datetime", FixtureDateTime)

    kst = timezone(timedelta(hours=9))
    now = FixtureDateTime.now(timezone.utc)
    day_start = now.astimezone(kst).replace(hour=0, minute=0, second=0, microsecond=0)
    today_iso = (day_start + timedelta(minutes=30)).astimezone(timezone.utc).isoformat()
    old_iso = (day_start - timedelta(days=3)).astimezone(timezone.utc).isoformat()
    pid = "sc-1:leg1:BTCUSDT:long"

    runtime = tmp_path / "runtime.sqlite3"
    con = _sqlite3.connect(str(runtime))
    con.executescript(
        """
        CREATE TABLE shadow_account_state (singleton_id INTEGER PRIMARY KEY, seed_equity REAL,
          cash_balance REAL, realized_pnl REAL, fees_paid REAL, funding_pnl REAL, utc_day TEXT,
          last_equity REAL);
        CREATE TABLE shadow_account_positions (position_id TEXT PRIMARY KEY, symbol TEXT,
          side TEXT, quantity REAL, average_entry_price REAL, position_version INTEGER,
          peak_favorable_price REAL, conformance_trough REAL);
        CREATE TABLE shadow_account_fills (event_id TEXT PRIMARY KEY, client_order_id TEXT,
          position_id TEXT, action TEXT, side TEXT, quantity REAL, price REAL, realized_pnl REAL,
          net_pnl REAL, net_r REAL, fee_quote REAL, observed_at TEXT, initial_risk_cash REAL,
          fill_risk_drift REAL, slippage_bps REAL);
        CREATE TABLE execution_order_facts (client_order_id TEXT PRIMARY KEY, scenario_id TEXT,
          leg_id TEXT, symbol TEXT, position_side TEXT, leverage INTEGER, style TEXT,
          strategy_id TEXT, order_kind TEXT, stop_price REAL, take_profit_price REAL,
          working_type TEXT, order_quantity REAL, initial_risk_cash REAL);
        CREATE TABLE effect_outbox (client_order_id TEXT PRIMARY KEY, action TEXT);
        CREATE TABLE execution_projections (client_order_id TEXT PRIMARY KEY, status TEXT);
        CREATE TABLE scenarios (scenario_id TEXT PRIMARY KEY, candidate_json TEXT,
          created_at TEXT, expires_at TEXT, status TEXT);
        CREATE TABLE scenario_legs (scenario_id TEXT, leg_id TEXT, runtime_json TEXT,
          revision INTEGER);
        CREATE TABLE shadow_funding_settlements (position_id TEXT, settlement_grid INTEGER,
          funding_amount REAL, settlement_at TEXT);
        """
    )
    con.execute(
        "INSERT INTO shadow_account_state VALUES (1, 10000.0, 9800.0, ?, ?, ?, '2026-09-03', 9790)",
        (realized, fees, funding),
    )
    con.execute(
        "INSERT INTO shadow_account_positions VALUES (?, 'BTCUSDT', 'long', 0.5, 100.0, 1, "
        "108.0, -0.25)",
        (pid,),
    )
    # ENTRY order fact = R 분모(initial_risk_cash / order_quantity)의 SSOT.
    con.execute(
        "INSERT INTO execution_order_facts VALUES ('co-entry','sc-1','leg1','BTCUSDT','long',5,"
        "'scalp','A5','market',NULL,NULL,'CONTRACT_PRICE',?,?)",
        (0.5, 5.0) if risk_denominator else (0.5, 0.0),
    )
    con.execute(
        "INSERT INTO execution_order_facts VALUES ('co-prot','sc-1','leg1','BTCUSDT','long',5,"
        "'scalp','A5','stop_market',90.0,NULL,'CONTRACT_PRICE',0.5,5.0)"
    )
    if with_tp:
        con.execute(
            "INSERT INTO execution_order_facts VALUES ('co-tp','sc-1','leg1','BTCUSDT','long',5,"
            "'scalp','A5','take_profit_market',NULL,120.0,'CONTRACT_PRICE',0.5,5.0)"
        )
        con.execute("INSERT INTO effect_outbox VALUES ('co-tp','protect')")
        con.execute("INSERT INTO execution_projections VALUES ('co-tp','new')")
    con.executemany(
        "INSERT INTO effect_outbox VALUES (?,?)",
        [("co-entry", "entry"), ("co-prot", "protect")],
    )
    con.executemany(
        "INSERT INTO execution_projections VALUES (?,?)",
        [("co-entry", "filled"), ("co-prot", "new")],
    )
    con.execute(
        "INSERT INTO shadow_account_fills VALUES ('ev1','co-entry',?,'entry','long',0.5,100.0,"
        "0.0,NULL,NULL,0.2,?,5.0,1.0,0.2)",
        (pid, today_iso),
    )
    con.execute(
        "INSERT INTO shadow_funding_settlements VALUES (?, 1, ?, ?)", (pid, funding, today_iso)
    )
    con.execute("INSERT INTO scenarios VALUES ('sc-1','{}',?,NULL,'active')", (today_iso,))
    con.execute(
        "INSERT INTO scenario_legs VALUES ('sc-1','leg1',?,0)", (json.dumps({"state": "waiting"}),)
    )
    con.execute("INSERT INTO scenarios VALUES ('sc-old','{}',?,NULL,'active')", (old_iso,))
    con.execute(
        "INSERT INTO scenario_legs VALUES ('sc-old','leg1',?,0)",
        (json.dumps({"state": "invalidated"}),),
    )
    con.commit()
    con.close()

    learning = tmp_path / "learning.sqlite3"
    con = _sqlite3.connect(str(learning))
    con.execute(
        "CREATE TABLE manage_decisions (seq INTEGER PRIMARY KEY, decision_id TEXT, "
        "position_id TEXT, record_json TEXT)"
    )
    # favorable_r 시계열: −0.4 → 0.6 → 0.25 (MFE 0.8 · 현재 0.25 · MAE −0.4).
    # 분모가 없는 시나리오에서는 봇도 두 값을 None 으로 적재한다(manage_execution._favorable_r:341-347
    # — 위험분모 부재/비양수면 보수적 abstain) → 픽스처가 그 사실을 그대로 재현한다.
    series = (
        ((-0.4, 0.1), (0.6, 0.8), (0.25, 0.8)) if risk_denominator
        else ((None, None), (None, None), (None, None))
    )
    for i, (fav, mfe) in enumerate(series, start=1):
        con.execute(
            "INSERT INTO manage_decisions VALUES (?,?,?,?)",
            (i, "d%d" % i, pid, json.dumps({
                "position_id": pid, "observed_at": today_iso, "favorable_r": fav,
                "max_favorable_r": mfe, "situation": "trend_alive", "action": "hold",
                "reason": "ok", "route": "r",
            })),
        )
    con.commit()
    con.close()

    risk_db = tmp_path / "risk_decisions.sqlite3"
    con = _sqlite3.connect(str(risk_db))
    con.execute(
        "CREATE TABLE risk_decisions (seq INTEGER PRIMARY KEY, lane TEXT, verdict TEXT, "
          "symbol TEXT, strategy_id TEXT, evaluated_at REAL, reasons_json TEXT, "
          "sizing_outcome TEXT, quantity REAL, notional REAL, risk_cash REAL, leverage REAL, "
          "bindings_json TEXT, intent_id TEXT, decision_id TEXT, scenario_id TEXT)"
    )
    con.executemany(
        "INSERT INTO risk_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            (1, "entry", "allowed", "BTCUSDT", "A5",
             (day_start + timedelta(minutes=5)).timestamp(), "[]", "resolved",
             0.5, 5000.0, 25.0, 10.0, '["margin_capacity"]', "intent-1", "decision-1", "sc-1"),
            (2, "entry", "deny", "ETHUSDT", "A6",
             (day_start + timedelta(minutes=6)).timestamp(), '["brand_new_reason_code"]',
             None, None, None, None, None, None, "intent-2", "decision-2", "sc-2"),
            # 오늘 창 밖(이틀 전) — all_time 에만 잡혀야 한다.
            (3, "add", "deny", "BTCUSDT", "A5",
             (day_start - timedelta(days=2)).timestamp(), '["kill_entries"]',
             None, None, None, None, None, None, "intent-old", "decision-old", "sc-old"),
        ],
    )
    con.commit()
    con.close()

    scan_db = tmp_path / "scan_dispositions.sqlite3"
    con = _sqlite3.connect(str(scan_db))
    con.execute(
        "CREATE TABLE scan_dispositions (seq INTEGER PRIMARY KEY, symbol TEXT, strategy_id TEXT, "
        "side TEXT, disposition TEXT, reason TEXT, opinion_fired INTEGER, "
        "first_opinion_id TEXT, first_scenario_id TEXT, first_event_time REAL, last_event_time REAL)"
    )
    con.executemany(
        "INSERT INTO scan_dispositions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [
            (1, "BTCUSDT", "A5", "long", "candidate", "scenario_materialized", 1,
             "opinion-1", "sc-1",
             (day_start + timedelta(minutes=1)).timestamp(),
             (day_start + timedelta(minutes=2)).timestamp()),
            (2, "ETHUSDT", "A6", "short", "abstain", "missing_required_evidence", 0,
             None, None,
             (day_start + timedelta(minutes=1)).timestamp(),
             (day_start + timedelta(minutes=2)).timestamp()),
            # 나흘 전 run — all_time 에만.
            (3, "SOLUSDT", "A6", "long", "reject", "unsupported_side", 1,
             "opinion-old", None,
             (day_start - timedelta(days=4)).timestamp(),
             (day_start - timedelta(days=4)).timestamp()),
        ],
    )
    con.commit()
    con.close()

    watch = tmp_path / "watch_dispositions.sqlite3"
    con = _sqlite3.connect(str(watch))
    con.execute(
        "CREATE TABLE watch_dispositions (scenario_id TEXT, leg_id TEXT, symbol TEXT, "
        "strategy_id TEXT, side TEXT, stage TEXT, code TEXT, bucket_start REAL, count INTEGER)"
    )
    con.executemany(
        "INSERT INTO watch_dispositions VALUES (?,?,?,?,?,?,?,?,?)",
        [
            ("sc-1", "leg1", "BTCUSDT", "A5", "long", "watch",
             "quarter_boundary_cooloff", (day_start + timedelta(minutes=3)).timestamp(), 2),
            ("sc-1", "leg1", "BTCUSDT", "A5", "long", "event",
             "leg_approached", (day_start + timedelta(minutes=4)).timestamp(), 1),
            ("sc-old", "leg1", "SOLUSDT", "A6", "long", "gate",
             "allocation:zero_weight", (day_start - timedelta(days=3)).timestamp(), 5),
        ],
    )
    con.commit()
    con.close()

    obs = tmp_path / "observations.sqlite3"
    con = _sqlite3.connect(str(obs))
    con.execute(
        "CREATE TABLE flow_observations (symbol TEXT, observed_at REAL, mark_price REAL)"
    )
    con.execute(
        "INSERT INTO flow_observations VALUES ('BTCUSDT', ?, ?)", (now.timestamp(), mark)
    )
    con.commit()
    con.close()

    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(runtime))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(learning))
    monkeypatch.setenv("CRYPTO_V3_RISK_DECISIONS_DB", str(risk_db))
    monkeypatch.setenv("CRYPTO_V3_SCAN_DISPOSITIONS_DB", str(scan_db))
    monkeypatch.setenv("CRYPTO_V3_WATCH_DISPOSITIONS_DB", str(watch))
    monkeypatch.setenv("CRYPTO_V3_OBSERVATIONS_DB", str(obs))
    return pid


def _fixture_reader(tmp_path):
    from dashboard.crypto_reader import CryptoReader

    return CryptoReader(tmp_path / "absent_export.json")


def test_open_position_row_carries_progress_r_and_protective_distances(tmp_path, monkeypatch):
    """진행 R 3종 + SL 거리(%·R) 가 실제 원장에서 산출돼 /api/trade 행에 실린다.

    분모 = ENTRY order fact 의 initial_risk_cash/order_quantity = 5.0/0.5 = 10.0 (봇 favorable_r
    분모와 동일식). mark 104 · SL 90 → 거리 14 = 13.4615% = 1.4R.
    """
    _seed_v3_stores(tmp_path, monkeypatch, with_tp=True)
    account = _fixture_reader(tmp_path).v3_account(20)
    assert account["available"] is True
    row = account["open_positions"][0]

    assert row["per_unit_risk"] == 10.0 and row["per_unit_risk_reason"] is None
    assert row["current_r"] == 0.25          # 마지막 관리 tick 의 favorable_r
    assert row["mfe_r"] == 0.8               # 레코드들의 max_favorable_r 최대
    assert row["mae_r"] == -0.4              # favorable_r 표본 최소(=MAE)
    assert row["conformance_trough"] == -0.25   # outlook 정합도 — MAE 와 다른 축
    assert row["manage_decision_count"] == 3
    assert row["mark_price"] == 104.0

    geometry = desk._position_r_geometry(row)
    assert geometry["sl_distance_pct"] == 13.4615
    assert geometry["sl_distance_r"] == 1.4
    assert geometry["sl_distance_reason"] is None
    assert geometry["tp1_distance_pct"] == 15.3846   # (120−104)/104
    assert geometry["tp1_distance_r"] == 1.6         # 16 / 10
    assert geometry["tp1_distance_reason"] is None


def test_short_position_distances_flip_sign_convention(tmp_path, monkeypatch):
    """숏은 SL 이 위·TP 가 아래다 — 부호 규약(양수=아직 남음)이 방향으로 뒤집힌다."""
    _seed_v3_stores(tmp_path, monkeypatch)
    row = {
        "direction": "SHORT", "mark_price": 100.0, "stop_loss": 110.0,
        "take_profit_1": 80.0, "per_unit_risk": 10.0, "per_unit_risk_reason": None,
    }
    geometry = desk._position_r_geometry(row)
    assert geometry["sl_distance_pct"] == 10.0 and geometry["sl_distance_r"] == 1.0
    assert geometry["tp1_distance_pct"] == 20.0 and geometry["tp1_distance_r"] == 2.0


def test_absent_protection_and_denominator_are_named_not_zeroed(tmp_path, monkeypatch):
    """빈칸은 0 이 아니라 **사유**로 나온다(§3-O⑤ — 0 은 '손절이 코앞'으로 읽힌다)."""
    _seed_v3_stores(tmp_path, monkeypatch, with_tp=False, risk_denominator=False)
    row = _fixture_reader(tmp_path).v3_account(20)["open_positions"][0]

    # ① R 분모가 없으면(진입 사실의 initial_risk_cash ≤ 0) R 축 전부 None + 사유
    assert row["per_unit_risk"] is None and row["per_unit_risk_reason"]
    assert row["current_r"] is None and row["current_r_reason"]
    assert row["mfe_r"] is None and row["mfe_r_reason"]

    geometry = desk._position_r_geometry(row)
    # ② SL 은 있으니 % 는 나오고 R 만 사유와 함께 빈다
    assert geometry["sl_distance_pct"] is not None
    assert geometry["sl_distance_r"] is None
    assert "분모" in geometry["sl_distance_reason"] or geometry["sl_distance_reason"]
    # ③ TP 보호주문 자체가 없으면 두 칸 다 None + 그 사실을 말하는 사유
    assert geometry["tp1_distance_pct"] is None and geometry["tp1_distance_r"] is None
    assert "익절가 없음" in geometry["tp1_distance_reason"]

    # ④ 마크가 없으면 거리 자체가 정의되지 않는다 — 0 을 지어내지 않는다
    no_mark = desk._position_r_geometry(dict(row, mark_price=None))
    assert no_mark["sl_distance_pct"] is None and "mark" in no_mark["sl_distance_reason"]


def test_costs_axis_surfaces_fees_and_funding(tmp_path, monkeypatch):
    """수수료·펀딩 축 — 리더가 생산하던 fees_paid + 아무도 안 읽던 funding_pnl 이 API 에 도달한다."""
    _seed_v3_stores(tmp_path, monkeypatch, realized=-100.0, fees=40.0, funding=-0.5)
    account = _fixture_reader(tmp_path).v3_account(20)["account"]

    assert account["funding_pnl"] == -0.5                       # 리더 신규 배선
    assert account["funding_settlements"]["count"] == 1
    assert account["funding_settlements"]["total"] == -0.5

    costs = desk._costs_block(account)
    assert costs["fees_paid"] == 40.0
    assert costs["funding_pnl"] == -0.5
    assert costs["funding_settlements_n"] == 1
    assert costs["fee_share_of_realized_loss"] == 40.0          # 40 / |−100| × 100
    assert costs["fee_share_reason"] is None
    assert costs["net_after_costs"] == -140.5                   # −100 − 40 + (−0.5)
    assert costs["fee_share_basis"]                             # 분모 정의를 항상 동봉


def test_cost_share_is_undefined_on_a_profit_and_says_so(tmp_path, monkeypatch):
    """실현이 이익이면 '손실 대비 수수료 비중'은 정의되지 않는다 — 0%로 위장하지 않는다."""
    _seed_v3_stores(tmp_path, monkeypatch, realized=+30.0, fees=5.0)
    costs = desk._costs_block(_fixture_reader(tmp_path).v3_account(20)["account"])
    assert costs["fee_share_of_realized_loss"] is None
    assert "손실이 아님" in costs["fee_share_reason"]
    assert costs["fees_paid"] == 5.0                            # 수수료 자체는 그대로 보인다


def test_costs_name_the_blank_when_the_account_is_unreadable():
    """계정 원장이 없으면 비용 칸은 사유를 들고 나온다(조용한 빈 dict 금지)."""
    costs = desk._costs_block(None)
    assert costs["fees_paid"] is None and costs["fees_reason"]
    assert costs["funding_pnl"] is None and costs["funding_reason"]
    assert costs["fee_share_of_realized_loss"] is None and costs["fee_share_reason"]


def test_risk_census_carries_all_time_and_sizing_causality(tmp_path, monkeypatch):
    """06 판정: 오늘 슬라이스 + **전 기간** 두 창 · 승인 행의 사이징 인과가 투영을 통과한다."""
    _seed_v3_stores(tmp_path, monkeypatch)
    reader = _fixture_reader(tmp_path)
    summary = reader.risk_decisions_summary(5)

    assert summary["today"] == {"entry_allowed": 1, "entry_deny": 1}
    assert summary["all_time"] == {"entry_allowed": 1, "entry_deny": 1, "add_deny": 1}
    assert summary["first_decision_at"] and summary["last_decision_at"]
    allowed = next(r for r in summary["recent"] if r["verdict"] == "allowed")
    assert allowed["bindings"] == ["margin_capacity"]

    desk_data = _desk_data()
    projected = desk_data.trade_extras(reader)["risk"]
    assert projected["all_time"] == {"entry_allowed": 1, "entry_deny": 1, "add_deny": 1}
    row = next(r for r in projected["recent"] if not r["deny"])
    assert row["sizing_outcome"] == "resolved"
    assert row["sizing_outcome_kr"] == "사이즈 산출됨"
    assert row["notional"] == 5000.0 and row["leverage"] == 10.0
    assert row["bindings"] == ["margin_capacity"]
    assert row["bindings_kr"] == ["증거금 여력"]


def test_unlabeled_deny_reason_shows_the_raw_code(tmp_path, monkeypatch):
    """사전에 없는 새 사유가 원장에 나타나도 **원문 그대로** 보인다(라벨 없다고 숨기지 않는다)."""
    _seed_v3_stores(tmp_path, monkeypatch)
    desk_data = _desk_data()
    projected = desk_data.trade_extras(_fixture_reader(tmp_path))["risk"]
    fresh = next(t for t in projected["deny_top"] if t["code"] == "brand_new_reason_code")
    assert fresh["label"] == "brand_new_reason_code" and fresh["labeled"] is False
    known = next(
        t for t in projected["deny_top_all_time"] if t["code"] == "kill_entries"
    )
    assert known["label"] == "KILL 스위치 활성" and known["labeled"] is True


def _assert_funnel_widget_contract(payload):
    """UI가 읽는 공통 키를 실제 생산자가 전 축·두 창에 제공하는지 잠근다."""
    assert payload["schema_version"] == "decision_funnel.v2"
    assert payload["axis_count"] == 9
    assert payload["axis_order"] == [axis["key"] for axis in payload["axes"]]
    for axis in payload["axes"]:
        assert set(axis) >= {"key", "label", "unit", "today", "all_time"}
        for window in ("today", "all_time"):
            assert set(axis[window]) >= {
                "available", "value", "display", "valid_n", "missing_n", "reason",
            }
    for window in ("today", "all_time"):
        assert set(payload[window]["scan"]) >= {
            "available", "reason", "abstain_total", "abstain_top",
        }


def test_funnel_counts_all_nine_ssot_axes_in_both_windows(tmp_path, monkeypatch):
    """S01의 9축이 오늘(KST)·전기간 두 창에 그대로 나오고 무거래일도 분모에 남는다."""
    _seed_v3_stores(tmp_path, monkeypatch)
    desk_data = _desk_data()
    funnel = desk_data.funnel_summary()

    _assert_funnel_widget_contract(funnel)
    assert funnel["available"] is True and funnel["kst_day"]
    assert funnel["as_of_kst"].endswith("+09:00")
    assert funnel["axis_order"] == [
        "opinion_firings", "materializations", "unique_scenarios", "entry_watch",
        "risk_evaluations", "unique_intents", "redecisions", "fills", "closures",
    ]
    today, all_time = funnel["today"], funnel["all_time"]

    assert today["opinion_firings"] == 1 and all_time["opinion_firings"] == 2
    assert today["materializations"] == 1 and today["unique_scenarios"] == 1
    assert today["scan"]["abstain_top"][0] == {
        "reason": "missing_required_evidence",
        "label": "필수 근거 부족(관측 미충족)",
        "count": 1,
    }
    assert today["scenario"]["by_state"]["waiting"] == 1
    assert today["scenario"]["by_state"]["invalidated"] == 0
    assert all_time["scenario"]["by_state"]["invalidated"] == 1
    from auto_trade.entry.lifecycle import LegState

    assert set(today["scenario"]["by_state"]) == {state.value for state in LegState}

    assert today["risk_evaluations"] == 2 and all_time["risk_evaluations"] == 3
    assert today["unique_intents"] == 2 and today["redecisions"] == 0
    assert today["fills"]["entries"] == 1 and today["fills"]["adds"] == 0
    assert today["closures"]["fully_closed_positions"] == 0
    assert today["closures"]["partially_closed_open_positions"] == 0

    denominator = funnel["calendar_day_denominator"]
    assert denominator["basis"] == "KST 달력일(무거래일 포함)"
    assert denominator["today"] == 1
    assert denominator["all_time"] == 5             # 나흘 전 첫 행부터 오늘까지, 무거래일 포함
    assert "후보" not in json.dumps(funnel, ensure_ascii=False)
    assert "통과율" not in json.dumps(funnel, ensure_ascii=False)


def test_funnel_contract_test_detects_a_removed_producer_key(tmp_path, monkeypatch):
    """축 정의 생산자에서 한 축을 제거하는 mutation을 응답 계약이 실제로 잡는다."""
    _seed_v3_stores(tmp_path, monkeypatch)
    from scripts.analysis import daily_self_review as daily_review

    monkeypatch.setattr(
        daily_review,
        "DECISION_FUNNEL_AXES",
        daily_review.DECISION_FUNNEL_AXES[1:],
    )
    mutated = _desk_data().funnel_summary()
    with pytest.raises(AssertionError):
        _assert_funnel_widget_contract(mutated)


def test_funnel_accounts_post_intent_leg_states_instead_of_reporting_zeroes(
    tmp_path, monkeypatch,
):
    """기존 5종 밖의 정식 LegState만 있어도 05 축에 전량 계상되어야 한다."""
    import sqlite3

    _seed_v3_stores(tmp_path, monkeypatch)
    runtime = tmp_path / "runtime.sqlite3"
    connection = sqlite3.connect(str(runtime))
    connection.execute("DELETE FROM scenario_legs")
    connection.executemany(
        "INSERT INTO scenario_legs VALUES ('sc-1', ?, ?, 1)",
        [
            ("leg-approved", json.dumps({"state": "approved"})),
            ("leg-working", json.dumps({"state": "working"})),
            ("leg-filled", json.dumps({"state": "filled"})),
        ],
    )
    connection.commit()
    connection.close()

    funnel = _desk_data().funnel_summary()
    by_state = funnel["today"]["scenario"]["by_state"]
    assert (by_state["approved"], by_state["working"], by_state["filled"]) == (1, 1, 1)
    axis = next(item for item in funnel["axes"] if item["key"] == "entry_watch")["today"]
    assert axis["value"]["leg_states"]["approved"] == 1
    assert axis["value"]["leg_states"]["working"] == 1
    assert axis["value"]["leg_states"]["filled"] == 1
    assert axis["missing_n"] == 0


def test_funnel_watch_store_honors_the_explicit_env_override(tmp_path, monkeypatch):
    """비표준 배치의 watch 원장은 runtime DB의 sibling으로 강제하지 않는다."""
    _seed_v3_stores(tmp_path, monkeypatch)
    custom_watch = tmp_path / "custom-watch.sqlite3"
    (tmp_path / "watch_dispositions.sqlite3").rename(custom_watch)
    monkeypatch.setenv("CRYPTO_V3_WATCH_DISPOSITIONS_DB", str(custom_watch))

    funnel = _desk_data().funnel_summary()
    assert funnel["today"]["watch"]["available"] is True
    assert funnel["today"]["watch"]["rows"] == 2


def test_funnel_all_time_window_has_a_long_cache_while_today_refreshes(
    tmp_path, monkeypatch,
):
    """15초 폴링은 오늘 창만 새로 읽고, 전기간의 무거운 스캔은 60초 이상 재사용한다."""
    _seed_v3_stores(tmp_path, monkeypatch)
    desk_data = _desk_data()
    from scripts.analysis import daily_self_review as daily_review

    real_window = daily_review.decision_funnel_window
    calls = []

    def counted_window(**kwargs):
        calls.append(kwargs.get("include_weapon_diagnostics"))
        return real_window(**kwargs)

    monkeypatch.setattr(daily_review, "decision_funnel_window", counted_window)
    now = desk_data.datetime.now(timezone.utc)
    first = desk_data.funnel_summary(now)
    second = desk_data.funnel_summary(now + timedelta(seconds=5))

    assert calls == [False, True, False]
    assert first["all_time_cache"]["ttl_seconds"] >= 60
    assert second["all_time_cache"]["as_of_kst"] == first["all_time_cache"]["as_of_kst"]


def test_crypto_desk_cache_runs_producers_outside_the_reader_lock():
    """느린 funnel 생산 중에도 다른 reader 키가 전역 락에 막히지 않는다."""
    key = "test:producer-outside-reader-lock"
    desk._CACHE.pop(key, None)
    acquired = []

    def producer():
        def probe():
            got = desk._READER_LOCK.acquire(timeout=0.2)
            acquired.append(got)
            if got:
                desk._READER_LOCK.release()

        thread = threading.Thread(target=probe)
        thread.start()
        thread.join(timeout=1.0)
        return {"available": True}

    assert desk._cached(key, producer) == {"available": True}
    assert acquired == [True]


def test_funnel_separates_entry_add_full_close_and_partial_open(tmp_path, monkeypatch):
    """07 체결과 종결을 합치지 않는다: ENTRY/ADD, 완전 종결/부분청산 후 열림은 별도다."""
    import sqlite3

    _seed_v3_stores(tmp_path, monkeypatch)
    runtime = tmp_path / "runtime.sqlite3"
    connection = sqlite3.connect(str(runtime))
    observed_at = connection.execute(
        "SELECT observed_at FROM shadow_account_fills WHERE event_id='ev1'"
    ).fetchone()[0]
    connection.executemany(
        "INSERT INTO shadow_account_fills VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("ev2", "co-add", "sc-1:leg1:BTCUSDT:long", "add", "long", 0.2, 101.0,
             0.0, None, None, 0.1, observed_at, 2.0, 1.0, 0.2),
            ("ev3", "co-reduce", "sc-1:leg1:BTCUSDT:long", "reduce", "long", 0.3, 102.0,
             0.0, None, None, 0.1, observed_at, 3.0, None, 0.2),
            ("ev4", "co-entry-2", "position-2", "entry", "long", 0.4, 100.0,
             0.0, None, None, 0.1, observed_at, 4.0, 1.0, 0.2),
            ("ev5", "co-protect-2", "position-2", "protect", "long", 0.4, 99.0,
             0.0, None, None, 0.1, observed_at, 4.0, None, 0.2),
        ],
    )
    connection.commit()
    connection.close()

    funnel = _desk_data().funnel_summary()
    today = funnel["today"]
    assert (today["fills"]["entries"], today["fills"]["adds"]) == (2, 1)
    assert today["closures"] == {
        "fully_closed_positions": 1,
        "partially_closed_open_positions": 1,
    }
    axes = {axis["key"]: axis for axis in funnel["axes"]}
    assert axes["fills"]["today"]["display"] == "ENTRY 2 · ADD 1"
    assert axes["closures"]["today"]["display"] == "완전 종결 1 · 부분청산 후 열림 1"


def test_funnel_names_a_missing_ledger_instead_of_hiding_the_stage(tmp_path, monkeypatch):
    """한 원장이 없으면 그 단만 사유와 함께 비고 나머지 단은 그대로 나온다(전면 소실 금지)."""
    _seed_v3_stores(tmp_path, monkeypatch)
    monkeypatch.setenv("CRYPTO_V3_SCAN_DISPOSITIONS_DB", str(tmp_path / "absent_scan.sqlite3"))
    desk_data = _desk_data()
    funnel = desk_data.funnel_summary()

    assert funnel["available"] is True                       # 나머지 단이 살아 있다
    axis = next(item for item in funnel["axes"] if item["key"] == "opinion_firings")
    assert axis["today"]["display"] == "— / 계측 없음"
    assert axis["today"]["valid_n"] == 0 and axis["today"]["missing_n"] > 0
    assert "absent_scan.sqlite3" in axis["today"]["reason"]
    risk_axis = next(item for item in funnel["axes"] if item["key"] == "risk_evaluations")
    assert risk_axis["today"]["available"] is True           # 다른 단은 무사


def test_engine_perf_adds_distribution_metrics():
    """전략 성적표: 합계 net-R 위에 평균승/평균패/손익비/기대값 — '크게 먹고 작게 잃나'의 재료."""
    desk_data = _desk_data()
    account = {"exits": [
        {"signal_engine": "A5", "net_r": 2.0, "is_dust": False},
        {"signal_engine": "A5", "net_r": 1.0, "is_dust": False},
        {"signal_engine": "A5", "net_r": -1.0, "is_dust": False},
        {"signal_engine": "A5", "net_r": -0.5, "is_dust": False},
        {"signal_engine": "A5", "net_r": -3.0, "is_dust": True},     # 먼지 제외
    ]}
    perf = desk_data._engine_perf(account)["A5"]

    assert perf["n"] == 4 and perf["wins"] == 2 and perf["losses"] == 2
    assert perf["avg_net_r"] == 0.375                 # 1.5 / 4
    assert perf["avg_win_r"] == 1.5                   # (2.0 + 1.0) / 2
    assert perf["avg_loss_r"] == -0.75                # (−1.0 − 0.5) / 2
    assert perf["payoff"] == 2.0                      # 1.5 / 0.75
    assert perf["expectancy_r"] == perf["avg_net_r"]  # 같은 표본의 분해(항등)
    assert perf["expectancy_note"]


def test_engine_perf_names_an_undefined_payoff():
    """전패/전승이면 손익비는 정의되지 않는다 — None + 사유(0 이나 inf 를 지어내지 않는다)."""
    desk_data = _desk_data()
    all_wins = desk_data._engine_perf(
        {"exits": [{"signal_engine": "A6", "net_r": 1.0, "is_dust": False}]}
    )["A6"]
    assert all_wins["payoff"] is None and "0건" in all_wins["payoff_reason"]
    assert all_wins["avg_loss_r"] is None and all_wins["avg_loss_r_reason"]

    all_losses = desk_data._engine_perf(
        {"exits": [{"signal_engine": "A6", "net_r": -1.0, "is_dust": False}]}
    )["A6"]
    assert all_losses["payoff"] is None and all_losses["payoff_reason"]
    assert all_losses["avg_win_r"] is None and all_losses["avg_win_r_reason"]


def test_desk_serves_the_new_axes_on_its_endpoints(desk_server):
    """엔드포인트 계약 — 새 키가 실제 응답에 존재한다(생산자만 만들고 끝내지 않는다 §3-O①).

    라이브 원장을 읽으므로 값은 단정하지 않는다(봇 가동 중이면 매초 바뀐다) — **키의 존재와
    빈칸의 사유 동봉**만 잠근다.
    """
    with urllib.request.urlopen(desk_server + "/api/overview", timeout=60) as resp:
        overview = json.loads(resp.read())
    if overview.get("available"):
        assert "costs" in overview
        costs = overview["costs"]
        assert set(costs) >= {
            "fees_paid", "funding_pnl", "funding_settlements_n",
            "fee_share_of_realized_loss", "fee_share_basis",
        }
        assert costs["fees_paid"] is not None or costs["fees_reason"]

    with urllib.request.urlopen(desk_server + "/api/trade", timeout=60) as resp:
        trade = json.loads(resp.read())
    if trade.get("available"):
        assert "funnel" in trade and "today" in trade["funnel"]
        assert set(trade["risk"]) >= {"all_time", "deny_top_all_time"}
        for row in trade["open_positions"]:
            assert set(row) >= {
                "current_r", "mfe_r", "mae_r", "sl_distance_pct", "sl_distance_r",
                "tp1_distance_pct", "tp1_distance_r", "per_unit_risk",
            }
            # 빈칸이면 반드시 사유가 붙는다
            assert row["current_r"] is not None or row["current_r_reason"]
            assert row["sl_distance_r"] is not None or row["sl_distance_reason"]

    with urllib.request.urlopen(desk_server + "/api/funnel", timeout=60) as resp:
        funnel = json.loads(resp.read())
    _assert_funnel_widget_contract(funnel)

    server_source = Path("scripts/ops/crypto_desk.py").read_text(encoding="utf-8")
    assert 'if self.path == "/api/funnel"' in server_source
    assert 'funnel = _funnel()' in server_source and '"funnel": funnel' in server_source
    assert '"funnel": _funnel()' in server_source            # /api/briefing · /api/trade 동일 생산자


def test_desk_batch_axis_version_tracks_replay_ssot():
    """desk_data._CURRENT_BATCH_VERSION 은 replay 그래프를 데스크 런타임에 끌어오지 않으려는
    상수 복제 — 드리프트는 이 테스트가 잠근다(SSOT = auto_trade.research.replay.batch.BATCH_VERSION)."""
    import sys
    sys.path.insert(0, str(Path("00_auto_trade/src").resolve()))
    from auto_trade.research.replay.batch import BATCH_VERSION

    import desk_data
    assert desk_data._CURRENT_BATCH_VERSION == BATCH_VERSION


# ══ 데이터 전달 위젯의 소비자 배선 (2026-09-03) ═══════════════════════════════════
#   §3-O①: 생산자(API 키)만 만들고 끝내면 화면은 여전히 침묵한다. 아래 두 테스트는 **UI 가
#   그 키를 실제로 읽고, 못 읽은 칸에 사유를 적는지**를 정적으로 잠근다. 새 위젯의 DOM id·
#   토글·접기 식별자도 여기서 고정한다(재배치가 조용히 위젯을 지우지 못하게).


def test_position_and_risk_widgets_consume_every_new_trade_key():
    """포지션 표(진행 R·MFE/MAE·보호선 거리·판정 수) + 06 판정 census(오늘/전기간·사이징 인과)."""
    ui = _ui_source()
    # ① 포지션 표 = 16열, 부가행 colspan 도 같이 넓어졌다
    for th in ("<th>현재 R</th>", "<th>MFE / MAE</th>", "<th>SL까지</th>",
               "<th>TP1까지</th>", "<th>판정</th>", "<th>배율</th>"):
        assert th in ui, f"포지션 열 누락: {th}"
    assert 'colspan="16"' in ui and 'colspan="11"' not in ui
    for key in ("p.current_r", "p.current_r_reason", "p.mfe_r", "p.mfe_r_reason",
                "p.mae_r", "p.mae_r_reason", "p.mae_r_basis", "p.conformance_trough",
                "p.per_unit_risk", "p.sl_distance_pct", "p.sl_distance_r", "p.sl_distance_reason",
                "p.tp1_distance_pct", "p.tp1_distance_r", "p.tp1_distance_reason",
                "p.manage_decision_count", "p.current_r_at"):
        assert key in ui, f"포지션 카드가 생산된 키를 읽지 않습니다: {key}"
    # ② 빈칸은 사유로 채운다 — '—' 로 접지 않는다
    for fn in ("function whyText(", "function rCell(", "function distCell("):
        assert fn in ui
    # ③ 먼지 의심 배지 = per_unit_risk 극소 신호(오류가 아니라 데이터 해석)
    assert "const R_DUST_LIMIT = 20;" in ui and "function dustBadge(" in ui and "먼지 의심" in ui
    # ④ 06 판정 census = 오늘/전기간 토글 + 라벨 없는 사유의 원문 코드 + 사이징 인과
    assert 'id="risk-window"' in ui and 'data-rw="today"' in ui and 'data-rw="all"' in ui
    assert "let riskWindow = 'today'" in ui
    for key in ("rk.all_time", "rk.deny_top_all_time", "rk.first_decision_at", "rk.last_decision_at",
                "t.labeled", "r.sizing_outcome_kr", "r.bindings_kr", "r.notional", "r.leverage"):
        assert key in ui, f"리스크 판정 패널이 생산된 키를 읽지 않습니다: {key}"
    assert "<th>사이징 결과</th>" in ui


def test_self_improvement_route_is_wired_and_serves_its_contract(desk_server):
    """U7 자가발전 라우트 — 라이브 원장을 읽으므로 **키의 존재와 사유 동봉**만 잠근다."""
    server_source = Path("scripts/ops/crypto_desk.py").read_text(encoding="utf-8")
    assert 'if self.path == "/api/self_improvement"' in server_source
    with urllib.request.urlopen(desk_server + "/api/self_improvement", timeout=60) as resp:
        payload = json.loads(resp.read())
    assert set(payload) >= {
        "schema_version", "available", "analytics", "drift", "registry", "coverage", "board",
        "generated_at", "cutoff",
    }
    if not payload.get("available"):
        assert payload.get("reason"), "실패는 사유를 달고 나와야 한다"
        return
    assert payload["schema_version"] == "desk.self-improvement.v1"
    # 표본 단위는 에피소드다 — 체결이 아니다.
    assert payload["analytics"]["episode_grain"] == "campaign_episode"
    # 드리프트 임계는 '미검증 초기값'임을 payload 가 스스로 말한다(과대 단정 금지).
    assert payload["drift_thresholds"]["status"] == "unverified initial"
    for verdict in payload["drift"]:
        assert verdict["verdict"] in {
            "drift", "stable", "insufficient_sample", "sigma_undefined"
        }
        assert verdict.get("z") is not None or verdict.get("reason")
    # 두 basis 는 각자의 칸에 있고, 표본 0 이면 사유가 붙는다.
    overall = payload["analytics"]["windows"]["all"]["overall"]
    for basis in payload["analytics"]["bases"]:
        block = overall["excursion"][basis]
        assert block["n_measured"] or block["reason"]
    assert overall["capture_ratio_median"] is not None or overall["capture_reason"]
    assert overall["profit_factor"] is not None or overall["profit_factor_reason"]
    # 그룹 합계 = 전체 합계(대사 불변식) — 라이브 값이어도 이 관계는 항상 참이다.
    for axis, rows in payload["analytics"]["windows"]["all"]["groups"].items():
        assert sum(row["episodes"] for row in rows) == overall["episodes"], axis
    # 자동 변경 금지 표는 고정이고, 승격은 기존 승인 경로 하나뿐이다.
    registry = payload["registry"]
    assert registry["approval_route"] == "/api/graduation_apply"
    assert len(registry["auto_change_forbidden"]) >= 5
    for item in payload["board"]:
        assert item["owner"] in {"lead", "대표님 승인"}
        assert item["evidence"]


def test_self_improvement_page_consumes_every_key_it_is_served():
    """생산자만 만들고 끝내지 않는다(§3-O①) — 화면이 실제로 그 키를 읽는지 정적으로 잠근다."""
    ui = _ui_source()
    assert 'id="si-drift"' in ui and 'id="si-board"' in ui
    assert 'id="si-breakdown"' in ui and 'id="si-registry"' in ui and 'id="si-policy"' in ui
    assert "async function loadSelfImprovement()" in ui
    assert "deskFetch('/api/self_improvement')" in ui
    for key in ("j.analytics", "j.drift", "j.board", "j.registry", "j.coverage",
                "j.drift_thresholds", "j.generated_at", "j.cutoff"):
        assert key in ui, f"자가발전 화면이 생산된 키를 읽지 않습니다: {key}"
    # 축·창·basis 선택은 화면 상태이고, 그 상태를 바꾸는 핸들러가 실제로 있다.
    for fn in ("function setSiAxis(", "function setSiWindow(", "function setSiBasis(",
               "function renderSiDiagnosis(", "function renderSiBreakdown(",
               "function renderSiRegistry("):
        assert fn in ui, f"자가발전 렌더러 누락: {fn}"
    # 상단 스트립 소유자는 U7 레인 하나다 — 두 fetch 소비자가 같은 칸에 쓰면 나중에 끝난
    # 쪽이 앞의 사실을 덮어써 화면이 원장과 달라진다(구 loadGrow 가 이 칸을 함께 썼다).
    grow_start = ui.index("async function loadGrow()")
    grow_end = ui.index("\ninitSidebar();", grow_start)
    grow_body = ui[grow_start:grow_end]
    assert "grow-strip" not in grow_body, "loadGrow 가 상단 스트립을 다시 소유합니다"
    for owner in ("function renderSiDiagnosis(", "function siFail("):
        assert owner in ui
    # 쓰는 자리는 U7 레인 두 곳(렌더·실패 시 비움)뿐이다.
    assert ui.count("$('grow-strip').innerHTML") == 2
    # 결측은 접지 않고 사유를 그대로 보여준다.
    assert "capture_reason" in ui and "profit_factor_reason" in ui
    # 정책 표는 화면에 박혀 있다.
    assert "auto_change_forbidden" in ui and "auto_change_allowed_with_budget" in ui


def test_costs_funnel_and_roster_widgets_are_wired_into_their_owner_surfaces():
    """비용=운영, 깔때기=기회, 전략 분포=학습·관제의 단일 소유를 잠근다."""
    ui = _ui_source()
    # ① 비용 축 — 공통 위젯 정의 + 운영 요약/성과 상세 소비
    assert "function costsMetrics(" in ui and "function costsCard(" in ui
    for key in ("c.fees_paid", "c.funding_pnl", "c.funding_settlements_n",
                "c.fee_share_of_realized_loss", "c.fee_share_basis",
                "c.net_after_costs", "c.net_after_costs_basis", "c.realized_pnl_gross"):
        assert key in ui, f"비용 축이 생산된 키를 읽지 않습니다: {key}"
    assert "costsCard(costs, 't2')" in ui and "setIfChanged('perf-left'," in ui
    assert "briefResultsCard(tradeBrief, tradeCosts)" in ui and "${costsMetrics(costs)}" in ui
    assert "costsCard(brief.costs" not in ui
    assert "누적 수수료" in ui and "비용 차감 net" in ui
    # ② 깔때기 — 9축 + 단위 주의문(단 사이 비율 자체를 만들지 않음)
    assert "function funnelCard(" in ui and 'class="funnel"' in ui
    assert "fn.unit_note" in ui
    assert "funnelCard(j.funnel" in ui
    assert "funnelCard(brief.funnel" not in ui
    for key in ("fn.axes", "axis.label", "axis.unit", "axis.today", "axis.all_time",
                 "metric.display", "metric.valid_n", "metric.missing_n", "metric.reason",
                 "fn.calendar_day_denominator", "fn.as_of_kst"):
        assert key in ui, f"깔때기 카드가 생산된 단계 키를 읽지 않습니다: {key}"
    assert "03 발화" in ui and "ENTRY·ADD" in ui
    assert "통과 확률 100%" not in ui
    assert "통과율" not in ui
    # ③ 전략 성적표 분포 지표
    # 본전(net-R 0)은 승도 패도 아니다(일일 자가복기 정의) — 열 이름이 그 사실을 말한다.
    for th in ("<th>승·패·본전</th>", "<th>평균 net-R</th>", "<th>손익비</th>"):
        assert th in ui, f"전략 표 열 누락: {th}"
    assert 'colspan="14"' in ui and 'colspan="10"' not in ui
    for key in ("x.wins", "x.losses", "x.flat", "x.avg_net_r", "x.avg_win_r", "x.avg_loss_r",
                "x.payoff", "x.payoff_reason", "x.expectancy_r", "x.expectancy_note",
                "x.perf_reason", "j.perf_note"):
        assert key in ui, f"전략 성적표가 생산된 키를 읽지 않습니다: {key}"


def test_briefing_is_crypto_first_and_survives_polling_rerender():
    ui = _ui_source()
    body = ui[ui.index('function renderBriefSnapshot('):ui.index('function renderMarketBand(')]
    for token in ("item('upcoming',upcomingCard", "item('account',",
                  "item('positions',seatCard", "item('markets',marketCard",
                  "item('news',newsCard", "item('whales',cohortCard", "item('calendar',calFold",
                  "item('health',healthCard", "restoreFolds($('pg-brief'))"):
        assert token in body
    today = body[body.rindex('renderBriefPanels(['):]
    assert "item('ai'" not in today
    assert today.index("item('markets'") < today.index("item('positions'") < today.index("item('account'")
    assert "item('funnel'" not in today and "item('recent'" not in today
    panels = ui[ui.index('function renderBriefPanels('):ui.index('function costsMetrics(')]
    for token in ('root.insertBefore(', 'setIfChanged(id, item.html)', 'restoreFolds(panel)',
                  'foldState.set(detail.dataset.fold, detail.open)', 'replacement?.focus({preventScroll:true})'):
        assert token in panels
    assert "$('brief-right').hidden = true" in panels
    for host in ('trade-left','trade-right','perf-left','perf-right'):
        assert f"setIfChanged('{host}'," in ui



# ── 2026-09-05 캠페인 3차 표면화: 시장관 · 호가북 · 노출 예산 · WS 평면 · 유동 관리 표본 ────────


def _seed_snapshot_ledger(path, *, market_view: dict, obi: dict, tick_iso: str) -> None:
    import sqlite3

    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE observation_snapshots (seq INTEGER PRIMARY KEY, symbol TEXT, observed_at REAL, "
        "captured_at REAL, mark_price REAL, levels_json TEXT, obi_json TEXT, tick_as_of REAL, "
        "market_view_json TEXT)"
    )
    stamp = datetime.fromisoformat(tick_iso).timestamp()
    for symbol in ("BTCUSDT", "ETHUSDT"):
        conn.execute(
            "INSERT INTO observation_snapshots (symbol, observed_at, captured_at, mark_price, levels_json, "
            "obi_json, tick_as_of, market_view_json) VALUES (?,?,?,?,?,?,?,?)",
            (symbol, stamp, stamp, 100.0, "{}", json.dumps(obi if symbol == "BTCUSDT" else {**obi, "usable": False, "reason": "depth_band_truncated"}),
             stamp, json.dumps(market_view)),
        )
    conn.commit()
    conn.close()


def test_market_view_and_order_book_are_quoted_from_the_observation_ledger(tmp_path, monkeypatch):
    """시장관은 최신 틱의 market_view_json 을, 호가북은 심볼별 obi_json 을 **인용**한다(재계산 0)."""
    desk_data = _desk_data()
    now = datetime(2026, 9, 5, 0, 5, tzinfo=timezone.utc)
    tick = "2026-09-05T00:04:30+00:00"
    _seed_snapshot_ledger(
        tmp_path / "obs.sqlite3",
        market_view={
            "tick_as_of": tick, "anchor_symbol": "BTCUSDT", "btc_bias": "up",
            "rs_rank": {"ETHUSDT": 1, "SOLUSDT": 2, "XRPUSDT": 3},
            "inputs_active": True, "reasons": ["rank_partial_horizons:BNBUSDT"], "revision": 7,
        },
        obi={
            "usable": True, "reason": "observed", "window_bps": 10.0, "bid_notional": 300.0,
            "ask_notional": 100.0, "imbalance": 0.5, "spread_bps": 0.7, "bid_levels": 612,
            "ask_levels": 640, "requested_limit": 500, "bid_band_covered": True,
            "ask_band_covered": True, "received_at": "2026-09-05T00:04:50+00:00",
        },
        tick_iso=tick,
    )
    monkeypatch.setattr(desk_data, "_SNAPSHOT_DB", tmp_path / "obs.sqlite3")

    view = desk_data.market_view_payload(now=now.timestamp())
    assert view["available"] is True
    # S07: 3심볼 유니버스 집합은 폐기됐다(R4 §2-c 항목 5) — 화면이 인용하는 것은 편향과 **전체
    # 상대강도 순서**이고, 그 심볼이 실제로 막혔는지는 배분 defer 사유가 말한다.
    assert view["bias_kr"] == "상승 편향" and view["inputs_active"] is True
    assert [r["short"] for r in view["ranks"]] == ["ETH", "SOL", "XRP"]
    assert view["rank_names"] == ["ETH", "SOL", "XRP"]
    assert "long_symbols" not in view and "short_symbols" not in view
    assert view["age_s"] == 30.0 and view["stale"] is False
    # 사유 코드는 한글 라벨 + 심볼 꼬리 — 미등록 코드는 원문이 남는다(숨김 금지).
    assert view["reasons_kr"] == ["일부 호라이즌만 참여 — 순위 제외 (BNB)"]
    eth = desk_data.market_view_for_symbol("ETHUSDT", now=now.timestamp())
    assert eth["rank"] == 1 and eth["rank_of"] == 3 and eth["anchor"] is False
    assert "long" not in eth and "short_side" not in eth
    bnb = next(s for s in view["symbols"] if s["symbol"] == "BNBUSDT")
    assert bnb["rank"] is None  # 순위에서 제외된 심볼 — 사유는 reasons_kr 이 싣는다

    book = desk_data.order_book_payload("BTCUSDT", now=now.timestamp())
    assert book["available"] is True and book["bid_share_pct"] == 75.0
    # 구 원장 행(source 필드 없음): 레벨 수가 REST 요청 한도(500)를 넘으면 로컬 호가북임이 사실로 증명된다.
    assert book["source_kind"] == "local_book" and "추정" in book["source"]
    # 신 원장 행(2026-09-05~): 생산자가 기록한 source 를 그대로 쓴다 — 레벨 수와 무관하게.
    recorded = desk_data.order_book_payload(
        "BTCUSDT",
        snapshot={"obi_json": json.dumps({"usable": True, "reason": "observed", "bid_notional": 1.0,
                                          "ask_notional": 1.0, "bid_levels": 20, "ask_levels": 20,
                                          "requested_limit": 500, "source": "rest_depth"})},
        now=now.timestamp(),
    )
    assert recorded["source_kind"] == "rest_depth" and "원장 기록" in recorded["source"]
    truncated = desk_data.order_book_payload("ETHUSDT", now=now.timestamp())
    assert truncated["available"] is False
    assert truncated["reason_kr"] == "호가 깊이가 ±밴드를 다 덮지 못함"
    board = desk_data.order_book_board(now=now.timestamp())
    assert [b["short"] for b in board["symbols"]] == ["BTC", "ETH", "SOL", "XRP", "BNB"]
    assert board["symbols"][2]["available"] is False  # SOL 행 없음 → 사유와 함께 미확인


def test_exposure_counts_unit_trades_and_declares_no_ceiling():
    """R = risk_cash / (자본 × 기준 리스크) — 게이트와 같은 단위.

    S07(R4 §2-c): 고정 2R/2R/3R 상한이 폐기돼 화면은 **상한 대비 여유**를 더 이상 계산하지 않는다.
    없는 게이트를 게이지로 그리면 대표님이 존재하지 않는 제약을 보게 되므로, 상한 키가 되살아나지
    않는 것까지 여기서 잠근다.
    """
    desk_data = _desk_data()
    claims = [{"kind": "position", "side": "long", "risk_cash": 100.0}] * 3 + [
        {"kind": "reservation", "side": "short", "risk_cash": 50.0},
    ]
    result = desk_data.exposure_from_claims(claims, equity=10_000.0, unit_risk_fraction=0.01)
    assert result["long_r"] == 3.0 and result["short_r"] == 0.5 and result["gross_r"] == 3.5
    for retired in ("max_side_r", "max_gross_r", "breached",
                    "long_headroom_r", "short_headroom_r", "gross_headroom_r"):
        assert retired not in result, retired
    # 자본 0/음수 · 단위 없음은 조용히 0 이 아니라 사유 있는 미확인
    assert desk_data.exposure_from_claims(
        claims, equity=0.0, unit_risk_fraction=0.01
    )["available"] is False


def test_stream_plane_reads_the_census_log_and_rates_frames():
    desk_data = _desk_data()
    line_a = ("2026-09-05T00:12:21.822Z INFO auto_trade.market_data.sources.binance_streams: market stream census "
              "frames=490000 mark=0 book_ticker=5 bars=0 synced=BNBUSDT,BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT "
              "unsynced=- silent=kline_1m,markPrice@1s max_bar_confirm_lag=n/a")
    line_b = line_a.replace("00:12:21.822Z", "00:13:21.822Z").replace("frames=490000", "frames=521229")
    parsed = desk_data.parse_census_line(line_b)
    assert parsed["frames"] == 521229 and parsed["synced"][1] == "BTCUSDT"
    assert parsed["unsynced"] == [] and parsed["silent"] == ["kline_1m", "markPrice@1s"]
    assert desk_data.parse_census_line("2026-09-05T00:13:22Z INFO x: something else") is None

    class _Reader:
        def logs(self, name, lines, level, query):
            assert query == "market stream census"
            return {"available": True, "lines": [line_a, "noise", line_b]}

    now = datetime(2026, 9, 5, 0, 13, 40, tzinfo=timezone.utc).timestamp()
    plane = desk_data.stream_plane_payload(_Reader(), now=now)
    assert plane["available"] is True
    assert plane["frames_per_s"] == pytest.approx((521229 - 490000) / 60.0, rel=1e-3)
    assert plane["synced"] == ["BNBUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]
    assert plane["silent"] == ["kline_1m", "markPrice@1s"] and plane["symbols_total"] == 5

    class _NoCensus:
        def logs(self, *args):
            return {"available": True, "lines": ["nothing here"]}

    assert desk_data.stream_plane_payload(_NoCensus())["available"] is False


def test_portfolio_board_and_opportunity_order_book_are_wired_for_desktop_and_phone():
    """시장관은 기회 근거, 노출·호가판은 포트폴리오, 심볼 호가북은 기회 상세에 배선한다."""
    ui = _ui_source()
    for needle in (
        'id="trade-market"', 'id="side-orderbook"',
        "function renderMarketBand(j)", "function renderOrderBookCard(j)",
        "renderMarketBand(j);", "renderOrderBookCard(j);", "function renderMarketBand(j)",
        "j.exposure || {}", "j.stream_plane || {}", "j.order_books || {}",
        "j.excursion_census || {}", "j.order_book || {}", "j.market_view",
        "mv.ranks", "ex.gross_r", "sp.silent", "ob.bid_share_pct",
        "xc.coefficient_rows",
        '.obi-bar i.bid { background: var(--rise); } .obi-bar i.ask { background: var(--fall); }',
        "@media (prefers-reduced-motion: reduce)",
        "transition: none",
    ):
        assert needle in ui, f"시장관/호가북 UI 배선 누락: {needle}"
    # S07: 고정 R 상한이 폐기돼 노출 게이지(``budgetBar`` · ``.budget-bar`` · role="meter")도 함께
    # 제거됐다 — 상한 없는 meter 는 존재하지 않는 게이트를 그린다. 되살아나지 않는 것까지 잠근다.
    for retired in ("function budgetBar(", ".budget-bar", 'role="meter"'):
        assert retired not in ui, f"S07 에서 제거된 노출 게이지 잔존: {retired}"
    # 빈 값·실패는 사유로 말한다(빈칸 침묵 금지)
    for reason in ("mv.reason || '시장관 미확인'", "ex.reason || '노출 미확인'",
                   "sp.reason || 'WS 평면 미확인'", "ob.reason_kr || ob.reason || '호가북 미확인'"):
        assert reason in ui, f"사유 표기 누락: {reason}"
    # 서버 계약: /api/trade 가 5개 섹션을 싣고 /api/observe 가 심볼 호가북·시장관 멤버십을 싣는다
    server = Path("scripts/ops/crypto_desk.py").read_text(encoding="utf-8")
    for key in ('"market_view": _section("market_view"', '"exposure": _section("exposure"',
                '"order_books": _section("order_books"', '"stream_plane": _section("stream_plane"',
                '"excursion_census": _section("excursion_census"'):
        assert key in server, f"서버 섹션 배선 누락: {key}"
    for key in (
        'payload["order_book"] = desk_data.observe_phase(',
        'lambda: desk_data.order_book_payload(payload["symbol"])',
        'payload["market_view"] = desk_data.observe_phase(',
        'lambda: desk_data.market_view_for_symbol(payload["symbol"])',
    ):
        assert key in server, f"서버 관측 단계 배선 누락: {key}"
    # 04 게이트 보류 코드는 한글 사전에 등록되어 있다(라벨 미등록 = 원문 노출은 허용, 침묵은 금지)
    desk_data = _desk_data()
    for code in ("allocation:zero_weight", "allocation:capital_exhausted",
                 "allocation:no_headroom", "strategy:not_entering"):
        assert code in desk_data.GATE_REASON_KR


def test_depth_ladder_marks_walls_and_cumulative_shares_without_interpreting():
    """호가 사다리(순수): 누적 명목·양측 공통 최대 대비 비율·중앙값 3배 초과 = 벽. 교차 호가는 거부."""
    desk_data = _desk_data()
    bids = [(100.0, 1.0), (99.9, 1.0), (99.8, 1.0), (99.7, 10.0), (99.6, 1.0)]  # 99.7 이 벽
    asks = [(100.1, 2.0), (100.2, 2.0), (100.3, 2.0), (100.4, 2.0), (100.5, 2.0)]
    ladder = desk_data.ladder_from_book(bids, asks, levels=5)
    assert ladder["available"] is True
    assert ladder["best_bid"] == 100.0 and ladder["best_ask"] == 100.1
    assert ladder["spread_bps"] == pytest.approx(0.1 / 100.05 * 10_000, rel=1e-4)
    assert [r["wall"] for r in ladder["bids"]] == [False, False, False, True, False]
    assert all(r["wall"] is False for r in ladder["asks"])
    # 누적 비율은 양측 공통 분모(더 큰 쪽 누적) — 가장 먼 행이 1.0 이 되는 쪽은 하나뿐
    assert ladder["bids"][-1]["share"] == pytest.approx(1.0)
    assert ladder["asks"][-1]["share"] == pytest.approx(ladder["ask_cum"] / ladder["bid_cum"], rel=1e-4)
    assert desk_data.ladder_from_book([(101.0, 1.0)] * 4, asks, levels=5)["available"] is False

    class _Book:
        received_at = datetime(2026, 9, 5, 0, 20, tzinfo=timezone.utc)

        def __init__(self):
            from auto_trade.market_data.models import BookLevel
            self.bids = tuple(BookLevel(p, q) for p, q in bids)
            self.asks = tuple(BookLevel(p, q) for p, q in asks)

    class _Source:
        calls = []

        def depth(self, symbol, limit):
            self.calls.append((symbol, limit))
            return _Book()

    desk_data._CACHE.pop("depth_ladder:SOLUSDT", None) if hasattr(desk_data, "_CACHE") else None
    payload = desk_data.depth_ladder_payload(
        "SOLUSDT", source=_Source(), now=datetime(2026, 9, 5, 0, 20, 30, tzinfo=timezone.utc).timestamp()
    )
    assert payload["available"] is True and payload["short"] == "SOL"
    assert payload["age_s"] == 30.0 and _Source.calls == [("SOLUSDT", 50)]
    assert "봇 원장 아님" in payload["source"]


def test_opportunity_tape_and_ladder_keep_ops_journal_in_its_owner_screen():
    ui = _ui_source()
    for needle in (
        "const marketCard = ", "호가 매수/매도", "tradeNow.market_view", "(tradeNow || {}).order_books",
        "관리 판정 저널", "j.decisions",
        "function ladderHtml(lad)", "ladderHtml(j.depth_ladder || {})", 'role="table" aria-label="호가 사다리',
        ".ladder .lrow.wall .n::after", "lwcWatch.candle.update(b);", "lwcWatch.bars = bars;",
        '<meta name="theme-color"', "touch-action: manipulation;",
        "text-wrap: balance;", "min-height: 2.75rem;",
    ):
        assert needle in ui, f"브리핑 테이프/피드·호가 사다리·터치 타깃 배선 누락: {needle}"
    assert "const feedCard = " not in ui
    trade = ui[ui.index("async function loadTrade()"):ui.index("async function loadPerf()")]
    assert "관리 판정 저널" in trade and "recentDaysCard(tradeBrief)" in trade
    server = Path("scripts/ops/crypto_desk.py").read_text(encoding="utf-8")
    assert 'payload["depth_ladder"] = desk_data.observe_phase(' in server
    assert 'lambda: desk_data.depth_ladder_payload(payload["symbol"])' in server


# ══ 구조 표시 수술 (2026-09-05 대표님 "지지 저항선이 너무 미친듯이 촘촘하다") ═══════
#   ① 차트 구조층 = 병합 zones(원시 levels 아님) ② 표시 병합에 폭 상한 ③ 수수료 자 = 봇 SSOT.


def _fee_pinned(desk_data, monkeypatch, taker: float) -> float:
    """표시용 LevelConfig 의 수수료 자를 고정한다 — 반환값 = 그때의 분리자(왕복)."""
    monkeypatch.setattr(
        desk_data, "_runtime_tuning_value",
        lambda key, default: taker if key == "execution.taker_fee_rate" else default,
    )
    desk_data._CACHE.pop("live-level-config:v1", None)
    return 2.0 * taker


def _drawing_rows(desk_data, closes, tf="15m", *, wick=5.0):
    """확정봉 행(``_parse_public_klines`` 모양) — 빗각 도면 단위테스트의 결정론적 입력."""
    interval = desk_data._INTERVAL_MS[tf]
    rows = []
    for index, close in enumerate(closes):
        open_ms = 1_700_000_000_000 + index * interval
        rows.append({
            "t": open_ms, "close_ms": open_ms + interval - 1,
            "o": close, "h": close + wick, "l": close - wick, "c": close, "v": 100.0,
            "quote_volume": None, "trade_count": None,
            "taker_buy": None, "taker_buy_quote": None,
            "is_closed": True, "progress": 1.0, "fetched_at": 1_700_000_500.0,
        })
    return rows


def _fills_db(path, rows):
    """마커 원장 최소 스키마(실 컬럼명·실값) — 데스크가 읽는 그대로."""
    import sqlite3

    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE shadow_account_fills ("
            "event_id TEXT PRIMARY KEY, position_id TEXT, action TEXT, side TEXT,"
            " quantity REAL, price REAL, net_r REAL, close_reason TEXT, observed_at TEXT)"
        )
        conn.executemany(
            "INSERT INTO shadow_account_fills (event_id, position_id, action, side, quantity,"
            " price, net_r, close_reason, observed_at) VALUES (?,?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()


def test_fill_markers_carry_side_role_and_realised_r(tmp_path, monkeypatch):
    """마커 하나가 **방향·역할·결과**를 스스로 말한다.

    구 payload 는 ``entry`` 불리언 하나뿐이라 화면이 롱/숏을 구분하지 못했다(2026-09-13
    대표님 지적). 진입 체결의 실현 R 은 원장에서 NULL 이고 그것을 0 으로 위장하지 않는다.
    """
    desk_data = _desk_data()
    db = tmp_path / "runtime.sqlite3"
    _fills_db(db, [
        ("e1", "scenario-a:leg1:BTCUSDT:long", "entry", "long", 0.3, 60000.0, None, None,
         "2026-09-12T10:00:00+00:00"),
        ("e2", "scenario-a:leg1:BTCUSDT:long", "add", "long", 0.1, 60100.0, None, None,
         "2026-09-12T10:30:00+00:00"),
        ("e3", "scenario-a:leg1:BTCUSDT:long", "reduce", "long", 0.2, 60800.0, 0.82,
         "manage:target_zone_reached", "2026-09-12T11:00:00+00:00"),
        ("e4", "scenario-b:leg1:BTCUSDT:short", "protect", "short", 0.2, 60900.0, -1.04,
         "protect:stop", "2026-09-12T12:00:00+00:00"),
        ("e5", "scenario-c:leg1:ETHUSDT:short", "entry", "short", 1.0, 2500.0, None, None,
         "2026-09-12T12:30:00+00:00"),
    ])
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", db)

    markers = {row["ts"]: row for row in desk_data._fill_markers("BTCUSDT")}
    assert len(markers) == 4                      # 다른 심볼(ETHUSDT)은 섞이지 않는다
    entry = markers["2026-09-12T10:00:00+00:00"]
    assert entry["side"] == "long" and entry["action"] == "entry" and entry["entry"] is True
    assert entry["net_r"] is None and entry["close_reason"] is None
    assert entry["quantity"] == 0.3 and entry["label"] == "진입"
    add = markers["2026-09-12T10:30:00+00:00"]
    assert add["action"] == "add" and add["entry"] is True and add["label"] == "추가 진입"
    exit_row = markers["2026-09-12T11:00:00+00:00"]
    assert exit_row["entry"] is False and exit_row["action"] == "reduce"
    assert exit_row["net_r"] == pytest.approx(0.82)
    assert exit_row["close_reason"] == "manage:target_zone_reached"
    protect = markers["2026-09-12T12:00:00+00:00"]
    assert protect["side"] == "short" and protect["net_r"] == pytest.approx(-1.04)
    assert protect["label"] == "보호주문 체결 (SL/TP)"
    # 하루치가 화면에 남도록 기본 창은 60행이다(구 30).
    assert inspect.signature(desk_data._fill_markers).parameters["limit"].default == 60


def test_chart_drawings_regression_draws_policy_horizons_not_a_fixed_bar_count():
    """회귀 빗각 = **시간 지평 S/M/L**(정책) — 전 TF 14봉 하드코딩은 사라졌다.

    대표님 지적(2026-09-13): "1분봉 14개로 빗각을 그릴 수 없다." 15m 480봉 창이면 S(16시간=64봉)
    ·M(3일=288봉)은 그려지고 L(3주=2016봉)은 **이력이 모자라다고 말한다** — 더 짧은 창으로
    몰래 대체하지 않는다.
    """
    desk_data = _desk_data()
    from auto_trade.market_data.horizons import TREND_ANGLE, bars_for
    from auto_trade.market_data.indicators import TREND_ATR_PERIOD, warmed_wilder_atr
    from auto_trade.market_data.models import Timeframe
    from auto_trade.market_data.regression import trend_angle

    closes = [100.0 * math.exp(0.0004 * i) for i in range(480)]
    rows = _drawing_rows(desk_data, closes)
    series = desk_data._rows_to_candles(rows)
    atr = warmed_wilder_atr(series, TREND_ATR_PERIOD)
    interval = desk_data._INTERVAL_MS["15m"]

    drawings, reason = desk_data._chart_drawings(rows, "15m")
    regressions = [d for d in drawings if d["kind"] == "regression"]
    assert [d["horizon"] for d in regressions] == ["S", "M"]
    # 못 그린 지평은 사유로 말한다(필요봉/보유봉) — 숨기지 않는다.
    assert reason == "insufficient_history:15m:L:2016/480"

    specs = {spec.role: spec for spec in TREND_ANGLE[Timeframe.M15]}
    for line in regressions:
        spec = specs[line["horizon"]]
        bars = bars_for(spec, Timeframe.M15)
        expected = trend_angle(series, horizon_seconds=spec.seconds,
                               tf=Timeframe.M15, atr=atr)
        # 표시층은 회귀를 다시 풀지 않는다 — 엔진 산출을 그대로 싣는다(이원화 방지).
        assert line["slope_atr_per_bar"] == pytest.approx(expected.slope_atr_per_bar)
        assert line["t_stat"] == pytest.approx(expected.t_stat)
        assert line["r2"] == pytest.approx(expected.r2)
        assert line["degrees_ui"] == pytest.approx(expected.degrees_ui)
        assert line["basis"] == "log_close" and line["price_axis"] == "linear"
        assert (line["lookback"], line["bars_required"]) == (bars, bars)
        assert line["horizon_seconds"] == spec.seconds
        assert line["lookback"] != TREND_ATR_PERIOD          # 14봉은 어느 지평에도 없다
        # 창 = 그 지평의 첫 봉, 오른쪽으로 정확히 5봉 연장.
        assert line["from"]["t"] == rows[-bars]["t"]
        assert line["to"]["t"] == rows[-1]["t"] + 5 * interval
        # 그린 직선의 봉당 가격 기울기 = ATR 정규화 값을 되곱한 것(무게중심 접선).
        span = (line["to"]["t"] - line["from"]["t"]) / interval
        assert (line["to"]["price"] - line["from"]["price"]) / span == pytest.approx(
            expected.slope_atr_per_bar * atr)
        # 적합은 마지막 확정봉이 닫혀야 끝난다 = 창 전체가 사후 구간(파선).
        assert line["confirmed_at"] == rows[-1]["close_ms"] + 1
        assert all(math.isfinite(line[end]["price"]) for end in ("from", "to"))
        assert line["slope_atr_per_bar"] > 0                 # 상승 창 → 양(+) 기울기

    labels = {d["horizon"]: d["label"] for d in regressions}
    assert labels["S"].startswith("15m 빗각 S · 16시간 · 64봉 · +")
    assert labels["M"].startswith("15m 빗각 M · 3일 · 288봉 · +")
    assert " ATR/봉 · t " in labels["S"]                      # 라벨 = 데이터만(해석 없음)

    # 하락 창은 부호가 뒤집힌다(부호를 잃지 않는다).
    falling, _ = desk_data._chart_drawings(
        _drawing_rows(desk_data, [100.0 * math.exp(-0.0004 * i) for i in range(480)]), "15m")
    assert all(d["slope_atr_per_bar"] < 0 for d in falling if d["kind"] == "regression")


def test_chart_drawings_horizon_reason_names_every_missing_horizon():
    """표시 창이 짧은 TF(1m 360봉)에서는 S 하나만 그려지고 M·L 은 사유로 남는다."""
    desk_data = _desk_data()
    rows = _drawing_rows(desk_data, [100.0 + 0.01 * i for i in range(360)], tf="1m", wick=0.2)
    drawings, reason = desk_data._chart_drawings(rows, "1m")
    assert [d["horizon"] for d in drawings if d["kind"] == "regression"] == ["S"]
    assert reason == "insufficient_history:1m:M:720/360; insufficient_history:1m:L:2880/360"
    # 표시 창은 정책의 3m **L** 지평(5일=2,400봉)까지 덮는다 — U9-b1 이후 창 길이를 정하는 것은
    # REST 한 요청의 가중치가 아니라 지평 정책이다(봉은 봇 저장소에서 온다).
    from auto_trade.market_data.horizons import ROLE_LONG as _ROLE_LONG, TREND_ANGLE as _TREND_ANGLE
    from auto_trade.market_data.horizons import bars_for as _bars_for
    from auto_trade.market_data.models import Timeframe as _Timeframe

    m3_long = next(spec for spec in _TREND_ANGLE[_Timeframe.M3] if spec.role == _ROLE_LONG)
    assert desk_data._CHART_TFS["3m"] >= _bars_for(m3_long, _Timeframe.M3)
    # 차트가 다루는 모든 interval 에 정책 행이 있어야 한다 — 없으면 도면 평면이 통째로 예외다.
    from auto_trade.market_data.horizons import PIVOT_K, TREND_ANGLE
    from auto_trade.market_data.models import Timeframe

    charted = {Timeframe(tf) for tf in desk_data._INTERVAL_MS}
    assert charted <= set(TREND_ANGLE) and charted <= set(PIVOT_K)


def test_chart_drawings_trendlines_anchor_on_confirmed_pivots_and_skip_degenerate():
    """추세선 = 최근 확정 피벗 2점. 피벗 k 는 **TF 별 정책값**이고 확정 시각은 계산이다."""
    desk_data = _desk_data()
    from auto_trade.market_data.horizons import PIVOT_K
    from auto_trade.market_data.indicators import confirmed_swing_highs
    from auto_trade.market_data.models import Timeframe

    closes = [100.0 + 0.5 * i + 8.0 * math.sin(i / 5.0) for i in range(200)]
    rows = _drawing_rows(desk_data, closes)
    series = desk_data._rows_to_candles(rows)
    pivot_k = PIVOT_K[Timeframe.M15]
    # 구 구현은 전 TF 가 ``LevelConfig.swing_pivot_k``(=2) 하나였다 — 15m 는 정책상 3이다.
    assert pivot_k == 3 != desk_data._live_level_config().swing_pivot_k
    highs = confirmed_swing_highs(series, pivot_k)

    drawings, _reason = desk_data._chart_drawings(rows, "15m")
    roles = [d["role"] for d in drawings if d["kind"] == "trendline"]
    assert roles == ["resistance", "support"]           # 역할당 1개, 그 이상은 클러터다
    line = next(d for d in drawings if d.get("role") == "resistance")
    anchor_index, anchor_price = highs[-2]
    newer_index, _newer_price = highs[-1]
    assert line["from"]["t"] == rows[anchor_index]["t"]
    assert line["from"]["price"] == pytest.approx(anchor_price)
    # 확정 시각 = 나중 피벗이 확정된 봉(i2 + k)이 닫힌 순간 — 그 앞은 사후 구간이다.
    assert line["confirmed_at"] == rows[newer_index + pivot_k]["close_ms"] + 1
    assert line["from"]["t"] < line["confirmed_at"] < line["to"]["t"]
    assert line["to"]["t"] == rows[-1]["t"] + 5 * desk_data._INTERVAL_MS["15m"]
    assert line["touches"] >= 2 and line["calc_window"] == len(series) - anchor_index
    assert line["price_axis"] == "linear"

    # 수평(기울기 0)은 레벨 평면이 이미 그린다 — 빗각으로 중복 발행하지 않는다.
    flat, _ = desk_data._chart_drawings(
        _drawing_rows(desk_data, [100.0 + (2.0 if i % 10 == 5 else 0.0) for i in range(200)]),
        "15m")
    assert [d for d in flat if d["kind"] == "trendline"] == []
    # 확정봉이 지평에 못 미치면 아무 선도 지어내지 않는다(대신 사유가 남는다).
    short, short_reason = desk_data._chart_drawings(_drawing_rows(desk_data, closes[:40]), "15m")
    assert short == [] and short_reason.startswith("insufficient_history:15m:S:64/40")
    assert desk_data._chart_drawings([], "15m") == ([], None)
    assert desk_data._chart_drawings(rows, "7m") == ([], None)


def test_chart_cutoff_publishes_the_display_fetch_clock():
    """표시 캔들은 엔진 프레임과 **별개 GET** 이다 — 그 시각을 숨기지 않고 싣는다."""
    desk_data = _desk_data()
    rows = _drawing_rows(desk_data, [100.0, 101.0, 102.0])
    rows.append({**rows[-1], "t": rows[-1]["t"] + desk_data._INTERVAL_MS["15m"],
                 "is_closed": False, "progress": 0.4})
    cutoff = desk_data._chart_cutoff(rows, "15m")
    assert cutoff["tf"] == "15m"
    assert cutoff["fetched_at"] == pytest.approx(1_700_000_500.0)
    # 진행봉은 확정 시계를 끌어올리지 못한다(리페인트 = 거짓 시각).
    assert cutoff["last_closed_close_ms"] == rows[-2]["close_ms"]
    empty = desk_data._chart_cutoff([], "15m")
    assert empty["tf"] == "15m"
    assert empty["fetched_at"] is None and empty["last_closed_close_ms"] is None
    # U9-b1: 소스 정체도 함께 나간다(메타 없이 부르면 구 공개-REST 경로라고 정직하게 말한다).
    assert empty["source"] == "public_rest"
    assert empty["revision_digest"] is None and empty["reason"] is None


def test_wire_candles_carry_only_the_fields_the_chart_reads():
    """전선 사본 = 렌더러가 읽는 6필드. 표시 창을 4배로 늘린 값이 폴링 무게가 되지 않는다.

    진행봉 메타(``is_closed``/``progress``)·taker/quote 집계는 **서버 내부** 파생 평면이 쓰는
    필드다. 화면은 t/o/h/l/c/v 만 읽으므로(shell.html paintWatchChart) 그것만 내보낸다 —
    원본 ``rows_by_tf`` 는 잘리지 않는다(빗각·시각 기준 계산이 그 위에서 돈다).
    """
    desk_data = _desk_data()
    rows = _drawing_rows(desk_data, [100.0, 101.0, 102.0])
    wire = desk_data._wire_candles(rows)
    assert [set(row) for row in wire] == [{"t", "o", "h", "l", "c", "v"}] * 3
    assert wire[0]["t"] == rows[0]["t"] and wire[2]["c"] == pytest.approx(102.0)
    assert rows[0]["is_closed"] is True          # 원본은 그대로
    assert desk_data._wire_candles([]) == []
    # 렌더러가 읽는 필드 집합과 어긋나면 차트가 조용히 빈다 — 그 계약을 여기서 잠근다.
    ui = _ui_source()
    for field in ("c.o", "c.h", "c.l", "c.c", "c.v", "candles[0].t"):
        assert field in ui, f"렌더러가 읽는 캔들 필드 계약 이탈: {field}"


def test_display_window_is_derived_from_the_horizon_policy(monkeypatch):
    """표시 창은 이제 REST 한 요청 상한이 아니라 **정책 지평**이 정한다 (U9-b1).

    구 계약은 "표시 창 <= 1,000(요청 상한)" 이었고, 그래서 15m L 지평(3주 = 2,016봉)은
    구조적으로 도달 불가였다(화면 ``insufficient_history:15m:L:2016/479``). 표시 봉이 봇의
    캔들 이력 저장소에서 오면서 그 상한이 사라진다 — 창은 그 TF 에서 실제로 그려야 하는
    가장 긴 지평에서 파생된다. 판독(문맥) 창은 **건드리지 않는다**.
    """
    from auto_trade.market_data.horizons import (
        CVD_DIVERGENCE, ROLE_LONG, STRUCTURE, TREND_ANGLE, bars_for,
    )
    from auto_trade.market_data.models import Timeframe

    desk_data = _desk_data()
    assert set(desk_data._CHART_TFS) == set(desk_data._LIVE_LEVEL_LIMITS)
    for tf, display in desk_data._CHART_TFS.items():
        timeframe = Timeframe(tf)
        longest = max(
            bars_for(spec, timeframe)
            for table in (TREND_ANGLE, STRUCTURE, CVD_DIVERGENCE)
            for spec in table[timeframe]
            if spec.role == ROLE_LONG
        )
        assert display == longest + desk_data._DISPLAY_WINDOW_MARGIN_BARS
        assert display >= desk_data._LIVE_LEVEL_LIMITS[tf]
    # 대표님이 보고 있던 바로 그 결핍: 15m L = 2,016봉이 이제 표시 창 안에 들어온다.
    assert desk_data._CHART_TFS["15m"] >= bars_for(TREND_ANGLE[Timeframe.M15][2], Timeframe.M15)


def test_live_kline_windows_serve_only_the_context_windows(monkeypatch):
    """REST 폴링은 이제 **문맥 창만** 받는다 — 표시 창은 저장소 소관(폴링 가중치 하락)."""
    desk_data = _desk_data()
    asked: dict[str, int] = {}

    def fake_klines(symbol, tf, limit=None):
        asked[tf] = int(limit if limit is not None else desk_data._LIVE_LEVEL_LIMITS[tf])
        return [{"t": 0, "close_ms": 1, "c": 1.0, "is_closed": True}]

    monkeypatch.setattr(desk_data, "_klines", fake_klines)
    monkeypatch.setattr(desk_data, "_cached", lambda _key, _ttl, producer: producer())

    desk_data._live_kline_windows("BTCUSDT")
    assert asked == dict(desk_data._LIVE_LEVEL_LIMITS)

    def weight(limit):                               # Binance USD-M klines 가중치 구간
        return 1 if limit <= 100 else 2 if limit < 500 else 5

    # 표시 TF 를 무엇으로 고르든 폴링 가중치가 같다(구 구현은 표시 TF 하나가 더 컸다).
    assert sum(weight(n) for n in asked.values()) == sum(
        weight(n) for n in desk_data._LIVE_LEVEL_LIMITS.values()
    )


def _seed_candle_history(tmp_path, symbol, tf, bars, *, last_open, received_at):
    """봇이 저장한 것과 같은 스키마의 캔들 이력을 만든다(실제 저장소 코드를 그대로 쓴다)."""
    from auto_trade.storage.candle_history import SqliteCandleHistoryStore
    from auto_trade.market_data.models import CandleBar, Timeframe, timeframe_seconds

    timeframe = Timeframe(tf)
    step = timedelta(seconds=timeframe_seconds(timeframe))

    class _Venue:
        def klines_with_received_time(self, _symbol, _timeframe, limit):
            series = tuple(
                CandleBar(
                    open_time=last_open - (bars - 1 - index) * step,
                    close_time=last_open - (bars - 2 - index) * step,
                    open=100.0 + index, high=101.0 + index, low=99.0 + index,
                    close=100.5 + index, volume=10.0 + index,
                )
                for index in range(bars)
            )
            return series[-limit:], received_at

    path = tmp_path / "candle_history.sqlite3"
    store = SqliteCandleHistoryStore(path, knowledge_clock=lambda: received_at)
    try:
        store.sync(symbol, timeframe, source=_Venue(), bars=bars)
    finally:
        store.close()
    return path


def test_display_window_reads_the_bot_store_and_appends_only_the_forming_bar(tmp_path, monkeypatch):
    """차트 종결봉 = **봇이 본 그 봉**(A1-13). 진행봉 1개만 공개 REST 로 붙인다."""
    desk_data = _desk_data()
    received_at = datetime(2026, 7, 18, 12, 0, tzinfo=timezone.utc)
    last_open = received_at - timedelta(minutes=15)
    path = _seed_candle_history(tmp_path, "BTCUSDT", "15m", 40, last_open=last_open,
                                received_at=received_at)

    monkeypatch.setattr(desk_data, "_CANDLE_HISTORY_DB", path)
    monkeypatch.setattr(desk_data, "_cached", lambda _key, _ttl, producer: producer())
    forming_open = int(received_at.timestamp() * 1000)

    def fake_klines(symbol, tf, limit=None):
        assert limit == 2, "진행봉은 limit=2 한 번으로만 받는다"
        return [
            {"t": forming_open - desk_data._INTERVAL_MS[tf],
             "close_ms": forming_open - 1, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 1.0,
             "is_closed": True, "progress": 1.0, "fetched_at": received_at.timestamp()},
            {"t": forming_open, "close_ms": forming_open + desk_data._INTERVAL_MS[tf] - 1,
             "o": 2.0, "h": 2.0, "l": 2.0, "c": 2.0, "v": 2.0,
             "is_closed": False, "progress": 0.3, "fetched_at": received_at.timestamp()},
        ]

    monkeypatch.setattr(desk_data, "_klines", fake_klines)
    rows, meta = desk_data._display_kline_window("BTCUSDT", "15m")

    assert meta["source"] == "candle_history"
    assert meta["forming_bar"] is True
    assert meta["revision_digest"]
    assert len(rows) == 41                      # 저장 종결 40 + 진행 1
    assert rows[-1]["is_closed"] is False
    assert all(row["is_closed"] for row in rows[:-1])
    # 저장소 종결봉이 _parse_public_klines 행 계약을 그대로 만족한다(소비자 무변경).
    assert rows[0]["close_ms"] - rows[0]["t"] + 1 == desk_data._INTERVAL_MS["15m"]
    assert desk_data._rows_to_candles(rows)[0].open_time.timestamp() * 1000 == rows[0]["t"]
    cutoff = desk_data._chart_cutoff(rows, "15m", meta)
    assert cutoff["source"] == "candle_history"
    assert cutoff["stored_bars"] == 40


def test_stored_history_clears_the_long_horizon_insufficiency_on_screen(tmp_path, monkeypatch):
    """대표님이 보고 있던 ``insufficient_history:15m:L:2016/479`` 가 **사라지는 경로**를 고정한다.

    원인은 임계값이 아니라 **보유량**이었다 — REST 한 요청(<=1,000)으로는 3주치 2,016봉을
    받을 수 없어 L 지평이 구조적으로 그려지지 않았다. 표시 봉이 봇 저장소에서 오면 그 결핍이
    없어진다. (그리고 보유량이 모자라면 여전히 사유가 남는다 — 숨기는 것이 아니라 채우는 것이다.)
    """
    from auto_trade.storage.candle_history import BackfillBudget, SqliteCandleHistoryStore
    from auto_trade.market_data.models import CandleBar, Timeframe

    desk_data = _desk_data()
    received_at = datetime(2026, 7, 18, 12, 0, tzinfo=timezone.utc)
    step = timedelta(minutes=15)
    total = desk_data._CHART_TFS["15m"] + 80
    last_open = received_at - step

    def bar(index):
        price = 100.0 * math.exp(0.0002 * index) + 0.8 * math.sin(index / 7.0)
        return CandleBar(
            open_time=last_open - (total - 1 - index) * step,
            close_time=last_open - (total - 2 - index) * step,
            open=price, high=price * 1.002, low=price * 0.998, close=price * 1.001,
            volume=10.0 + index % 13,
        )

    series = tuple(bar(index) for index in range(total))

    class _Venue:
        def klines_with_received_time(self, _symbol, _timeframe, limit):
            return series[-limit:], received_at

        def klines_range(self, _symbol, _timeframe, start, end_exclusive):
            page = [b for b in series if b.open_time >= start and b.close_time <= end_exclusive]
            return tuple(page[:1000])

    path = tmp_path / "candle_history.sqlite3"
    store = SqliteCandleHistoryStore(path, knowledge_clock=lambda: received_at)
    try:
        store.sync("BTCUSDT", Timeframe.M15, source=_Venue(), bars=1500, now=received_at)
        budget = BackfillBudget(max_requests_per_call=6, min_request_interval_seconds=0.0)
        store.backfill("BTCUSDT", Timeframe.M15, source=_Venue(), now=received_at,
                       budget=budget, sleep=lambda _s: None)
        held = store.stored_bars("BTCUSDT", Timeframe.M15)
    finally:
        store.close()
    assert held >= 2016, f"픽스처가 L 지평을 못 채웠다: {held}"

    monkeypatch.setattr(desk_data, "_CANDLE_HISTORY_DB", path)
    monkeypatch.setattr(desk_data, "_cached", lambda _key, _ttl, producer: producer())
    monkeypatch.setattr(desk_data, "_klines", lambda symbol, tf, limit=None: [])
    rows, meta = desk_data._display_kline_window("BTCUSDT", "15m")
    assert meta["source"] == "candle_history"
    assert len(rows) >= 2016

    drawings, reason = desk_data._chart_drawings(rows, "15m")
    horizons = [d["horizon"] for d in drawings if d["kind"] == "regression"]
    assert "L" in horizons, f"L 빗각이 여전히 안 그려진다 (reason={reason})"
    assert "insufficient_history:15m:L" not in (reason or "")


def test_horizon_resolution_counts_closed_bars_not_rows(monkeypatch):
    """행 수가 아니라 **종결봉 수**가 지평을 판정한다 — 마지막 행은 진행봉이다(astra A4 #6).

    구 표시 창은 3m 480행이었고, 마지막 행이 진행봉이면 종결봉은 479개여서 M 지평(480봉)이
    ``insufficient_history:3m:M:480/479`` 로 읽혔다. 임계값 문제가 아니라 **회계** 문제다:
    창을 정책 봉수 + 진행봉 여유로 요청해야 한다.
    """
    from auto_trade.market_data.horizons import TREND_ANGLE, bars_for
    from auto_trade.market_data.models import Timeframe

    desk_data = _desk_data()
    tf, timeframe = "3m", Timeframe.M3
    medium = next(spec for spec in TREND_ANGLE[timeframe] if spec.role == "M")
    need = bars_for(medium, timeframe)

    def rows_with_forming(closed_count):
        rows = _drawing_rows(
            desk_data,
            [100.0 * math.exp(0.00015 * i) + 0.4 * math.sin(i / 6.0) for i in range(closed_count)],
            tf=tf, wick=0.3,
        )
        forming = {**rows[-1],
                   "t": rows[-1]["t"] + desk_data._INTERVAL_MS[tf],
                   "close_ms": rows[-1]["close_ms"] + desk_data._INTERVAL_MS[tf],
                   "is_closed": False, "progress": 0.5}
        return rows + [forming]

    # 정확히 need 행 = 종결 need-1 → M 은 **못 그린다**, 그리고 그 사실을 사유로 말한다.
    short_rows = rows_with_forming(need - 1)
    assert len(short_rows) == need
    _, short_reason = desk_data._chart_drawings(short_rows, tf)
    assert f"insufficient_history:{tf}:M:{need}/{need - 1}" in (short_reason or "")

    # 정책 봉수 + 진행봉 여유 → 종결봉이 need 를 채워 M 이 그려진다.
    enough_rows = rows_with_forming(need)
    drawings, reason = desk_data._chart_drawings(enough_rows, tf)
    assert "M" in [d["horizon"] for d in drawings if d["kind"] == "regression"], reason
    assert f"insufficient_history:{tf}:M" not in (reason or "")
    # 그리고 전 TF 에서 표시 창이 **가장 긴 지평 + 진행봉 1행** 이상을 갖는다 — 진행봉이
    # 어떤 지평도 한 봉 차이로 떨어뜨리지 못한다는 불변식(여유를 0 으로 내리면 여기서 깨진다).
    from auto_trade.market_data.horizons import CVD_DIVERGENCE, ROLE_LONG, STRUCTURE

    for chart_tf, display in desk_data._CHART_TFS.items():
        chart_timeframe = Timeframe(chart_tf)
        longest = max(
            bars_for(spec, chart_timeframe)
            for table in (TREND_ANGLE, STRUCTURE, CVD_DIVERGENCE)
            for spec in table[chart_timeframe]
            if spec.role == ROLE_LONG
        )
        assert display >= longest + 1, f"{chart_tf}: 진행봉 1행 여유가 없다"


def test_display_window_says_why_when_the_store_is_missing(tmp_path, monkeypatch):
    """저장소가 없으면 **사유**를 싣는다 — 빈 화면·조용한 대체 금지(§3-O⑤)."""
    desk_data = _desk_data()
    monkeypatch.setattr(desk_data, "_CANDLE_HISTORY_DB", tmp_path / "absent.sqlite3")
    monkeypatch.setattr(desk_data, "_cached", lambda _key, _ttl, producer: _safe(producer))
    monkeypatch.setattr(
        desk_data, "_cached_reason", lambda _key: "OperationalError: unable to open database file"
    )
    monkeypatch.setattr(
        desk_data, "_klines",
        lambda symbol, tf, limit=None: [
            {"t": 0, "close_ms": desk_data._INTERVAL_MS[tf] - 1, "o": 1.0, "h": 1.0, "l": 1.0,
             "c": 1.0, "v": 1.0, "is_closed": True, "progress": 1.0, "fetched_at": 1.0}
        ],
    )
    rows, meta = desk_data._display_kline_window("BTCUSDT", "15m")

    assert meta["source"] == "public_rest_context"
    assert meta["reason"].startswith("candle_history_unavailable")
    assert rows, "사유를 싣되 화면의 다른 평면을 지우지 않는다"
    assert desk_data._chart_cutoff(rows, "15m", meta)["reason"] == meta["reason"]


def _safe(producer):
    try:
        return producer()
    except Exception:
        return None


def test_watch_chart_marks_direction_role_and_result():
    """차트가 롱/숏·추가진입·청산 결과를 **모양과 색**으로 말한다(두 렌더러 공통 판정)."""
    ui = _ui_source()
    for needle in (
        "function watchMarkerStyle(m)",          # 두 렌더러가 같은 판정을 쓴다
        "const CH_UP = '#FF453A', CH_DOWN = '#0A84FF', CH_ACCENT_RGB = '255,214,10'",
        "shape: style.long ? 'arrowUp' : 'arrowDown'",
        "shape: 'circle'",
        "size: style.add ? 0.7 : 1",
        "function watchDrawingSegments(drawings)",
        "seg.solid ? lib.LineStyle.Solid : lib.LineStyle.Dashed",
        # 빗각 3지평 = 같은 색조 · 굵기 1/2/3 · 알파 0.9/0.7/0.5(두 렌더러 공통 판정).
        "const WATCH_HORIZON_INK = { S: { width: 1, alpha: 0.9 }, M: { width: 2, alpha: 0.7 }, L: { width: 3, alpha: 0.5 } }",
        "WATCH_HORIZON_INK[d.horizon]", "lineWidth: seg.width", "ctx.lineWidth = seg.width + 0.3",
        "setVisibleLogicalRange(",
        "WATCH_VISIBLE_BARS", "CANVAS_WATCH_BARS",
        "▲ 롱 진입", "▼ 숏 진입", "● 청산",       # 범례
        "／ 빗각 S·M·L", "저항 추세선", "지지 추세선", "파선 = 확정 전 사후 구간",
        "빗각 미표시 — ",                          # 못 그린 지평 사유를 화면이 말한다
        # U9-b1: 표시 봉이 봇 저장소에서 오면 "엔진과 같은 봉"이라고 말하고, 못 읽었으면
        # 그 사실과 사유를 말한다(둘 다 화면에 있어야 한다 — 숨김 금지).
        'id="chart-cutoff"', "엔진과 같은 봉", "봇 저장소 미사용 — 공개 GET 문맥 창",
    ):
        assert needle in ui, f"차트 마커·빗각 배선 누락: {needle}"
    script = _ui_script()
    # 판정 함수는 정의 1 + lwc 1 + 캔버스 1 — 렌더러마다 다시 쓰면 그것이 이원화다.
    assert script.count("watchMarkerStyle(") == 3
    assert script.count("watchDrawingSegments(") == 3
    # 구 마커(방향 없는 노란 화살표)는 남지 않는다.
    assert "color: '#FFD60A'," not in script


def test_watch_chart_draws_merged_zones_instead_of_raw_levels():
    """차트 구조층이 서버 병합 구간을 그린다 — 원시 앵커 뿌리기와 임의 상수 dedup 은 사라졌다.

    실측(2026-09-05 라이브): 15분 차트에 지지 10 + 저항 10 + 노드 8 이 그대로 찍혀 1h 스윙선이
    0.1~0.4% 간격으로 겹쳤다. 구조 구간 카드는 이미 같은 zones 를 쓰고 있었으므로 차트만
    원시선에 남아 있던 이원화였다.
    """
    ui = _ui_source()
    for needle in (
        "function watchChartLevels(st, lastPx, showMicro)",
        "zones.supports", "zones.resistances", "zones.micro_supports", "zones.micro_resistances",
        "st.separation_fraction",                       # dedup 자 = 서버(수수료) 값
        "x.layer === 'zone'", "lineWidth: x.weight",    # 밴드층 + 증거 굵기
        "if (!n || !n.structural",                      # 매물대는 구조 TF(1h+)만
        "paintWatchChart(j.candles || [], markers, liveStructure,",
        "▭ 저항 구간", "▭ 지지 구간", "15분 단기 구간", "매물대(1시간 이상)",
    ):
        assert needle in ui, f"차트 구조층 배선 누락: {needle}"
    # 임의 dedup 상수(0.06%)는 제거 — 자는 서버가 준다(없으면 아무것도 숨기지 않는다).
    assert "0.0006" not in ui
    assert "watchChartLevels(lv" not in ui
    # 두 렌더러는 여전히 같은 판정 함수를 공유한다(이원화 방지 계약).
    script = _ui_script()
    assert script.count("watchChartLevels(") == 3      # 정의 1 + lwc 1 + 캔버스 1
    assert script.count("watchChartRange(") == 3


def test_display_zone_merge_has_a_width_cap_and_a_real_coordinate_mid(monkeypatch):
    """표시 병합 = 봇 book 과 같은 2조건(대표 거리 + 폭 상한). 사슬 발산이 잠긴다.

    구 구현은 '직전 그룹 상단 + gap' 단일연결이라 0.08% 씩 떨어진 선 5개가 폭 제한 없이
    한 구간(0.32% — 수수료 자 0.10% 의 3배)으로 자랐다. 실측 ETH 0.44% 구간의 원인.
    """
    desk_data = _desk_data()
    separation = _fee_pinned(desk_data, monkeypatch, 0.0005)   # 왕복 0.10% → gap 0.1
    try:
        mark = 100.0
        chain = [
            {"price": price, "low": price - 0.005, "high": price + 0.005,
             "timeframe": "1h", "kind": "swing", "strength": 0.5, "touch_count": 2}
            for price in (99.0, 98.92, 98.84, 98.76, 98.68)
        ]
        zones = desk_data._cluster_live_zones(chain, mark, "support")

        assert len(zones) >= 2, "사슬이 여전히 한 구간으로 발산했다"
        for zone in zones:
            assert zone["high"] - zone["low"] <= 2.0 * separation * mark + 1e-9
            assert zone["mid"] in {item["price"] for item in chain}, "중심선이 실좌표가 아니다"
        assert zones[0]["mid"] == 99.0                      # 현재가에서 가까운 순
        assert zones[0]["role"] == "support"

        # 자 안쪽(0.05 < gap 0.1)이면 여전히 한 구간으로 합쳐지고 근거가 합산된다.
        merged = desk_data._cluster_live_zones(
            [
                {"price": 99.0, "low": 98.99, "high": 99.01, "timeframes": ["1h"],
                 "confluence": 1, "kind": "swing", "strength": 0.4, "touch_count": 2},
                {"price": 99.05, "low": 99.04, "high": 99.06, "timeframes": ["4h", "1h"],
                 "confluence": 2, "kind": "swing", "strength": 0.9, "touch_count": 3},
            ],
            mark, "support",
        )
        assert len(merged) == 1
        assert merged[0]["confluence"] == 3                 # 1 + (이미 병합된) 2
        assert merged[0]["timeframes"] == ["1h", "4h"]      # 느린 시간축이 뒤(초 오름차순)
        assert merged[0]["mid"] == 99.05                    # 대표 = 가장 느린 4h 근거를 가진 항목
        assert merged[0]["touch_count"] == 3
    finally:
        desk_data._CACHE.pop("live-level-config:v1", None)


def test_live_level_config_follows_the_taker_fee_dial(monkeypatch):
    """표시 구조 잣대 = 봇과 같은 왕복 taker 수수료(app/fees + execution.taker_fee_rate 다이얼).

    구 모듈 상수 ``LevelConfig()`` 는 코드 기본값에 고정이라, 봇이 다이얼로 수수료를 올려도
    데스크만 더 촘촘한 자로 구조를 승격시켰다(같은 화면 두 자).
    """
    from auto_trade.app.fees import DEFAULT_TAKER_FEE_RATE
    from auto_trade.storage.config import EXECUTION_TAKER_FEE_KEY

    assert EXECUTION_TAKER_FEE_KEY == "execution.taker_fee_rate"
    desk_data = _desk_data()
    try:
        desk_data._CACHE.pop("live-level-config:v1", None)
        live_taker = desk_data._runtime_tuning_value(EXECUTION_TAKER_FEE_KEY, DEFAULT_TAKER_FEE_RATE)
        assert desk_data._live_level_config().min_structure_separation_fraction == pytest.approx(
            2.0 * live_taker
        )
        separation = _fee_pinned(desk_data, monkeypatch, 0.0009)
        assert desk_data._live_level_config().min_structure_separation_fraction == pytest.approx(
            separation
        )
    finally:
        desk_data._CACHE.pop("live-level-config:v1", None)


def test_live_structure_payload_publishes_the_separation_ruler():
    """차트가 자기 상수를 갖지 않도록 서버가 분리자를 함께 내려준다(§3-O 소비자 배선)."""
    desk_data = _desk_data()
    now_s = datetime.now(timezone.utc).timestamp()
    rows_by_tf = {}
    for tf, interval_ms in {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000}.items():
        end_open = int(now_s * 1000 // interval_ms) * interval_ms - interval_ms
        rows_by_tf[tf] = [{
            "t": end_open - (47 - index) * interval_ms,
            "close_ms": end_open - (47 - index) * interval_ms + interval_ms - 1,
            "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.0, "v": 1000.0,
            "quote_volume": None, "trade_count": 10, "taker_buy": 500.0,
            "taker_buy_quote": None, "is_closed": True, "progress": 1.0,
            "fetched_at": now_s,
        } for index in range(48)]

    payload = desk_data._build_live_structure(
        "BTCUSDT", rows_by_tf,
        {"mark": 100.0, "last": 100.0, "high": 101.0, "low": 99.0,
         "source_time_ms": int(now_s * 1000)},
    )

    assert payload["available"] is True
    assert payload["separation_fraction"] == pytest.approx(
        desk_data._live_level_config().min_structure_separation_fraction
    )
    for role in ("supports", "resistances", "micro_supports", "micro_resistances"):
        assert isinstance(payload["zones"][role], list)
    for row in [*payload["levels"]["supports"], *payload["levels"]["resistances"]]:
        assert row["timeframes"] and row["confluence"] >= 1   # 병합 근거가 표까지 도달
    # U14: 차트·표가 읽는 근거리 키가 이 평면에서 **실제로 생산된다**. 이 픽스처의 테이프는
    # 평평해 피벗이 없으므로 목록은 비지만, 그것은 "관측됨 · 0 건"이지 "미기록"이 아니다 —
    # 두 상태가 같은 모양으로 나오면 화면이 구 행과 빈 판독을 영원히 구분하지 못한다.
    assert payload["levels"]["near"]["recorded"] is True
    assert payload["levels"]["near"]["levels"] == []
    assert "실제 0건" in payload["levels"]["near"]["reason"]


def test_near_levels_kr_tells_empty_apart_from_unrecorded_and_from_failure():
    """U14 근거리 표 — '없음'·'미기록'·'레벨북 실패'는 서로 다른 사실이다(§3-O⑤ 숨김 금지)."""
    from auto_trade.structure.book import NEAR_STRUCTURE_WINDOW_BARS
    from auto_trade.market_data.models import Timeframe

    desk_data = _desk_data()
    stored = {
        "mark_price": 100.0, "supports": [], "resistances": [], "nodes": [],
        "structure_abstained_timeframes": [],
        "near_levels": [{
            "id": "BTCUSDT:3m:swing:feedfacefeedface",
            "lo": 99.47, "mid": 99.5, "hi": 99.52, "role": "support", "timeframe": "3m",
            "touch_count": 5, "rejection_count": 3,
            "newest_touch_at": 1_750_000_000.0, "confirmed_at": 1_750_000_180.0,
            "base_strength": 0.42,
        }],
        "near_levels_truncated": 2,
    }
    near = desk_data._levels_kr(stored, 100.0)["near"]
    assert near["recorded"] is True and near["reason"] is None and near["truncated"] == 2
    row = near["levels"][0]
    assert row["role_kr"] == "지지" and row["touch_count"] == 5 and row["rejection_count"] == 3
    assert row["distance_pct"] == pytest.approx(-0.5)
    # 차트가 그을 선 길이는 화면 상수가 아니라 **생산자 창 표**에서 온다(이원화 금지).
    assert row["window_seconds"] == NEAR_STRUCTURE_WINDOW_BARS[Timeframe.M3] * 180

    unrecorded = desk_data._levels_kr({k: v for k, v in stored.items()
                                       if not k.startswith("near_levels")}, 100.0)["near"]
    assert unrecorded["recorded"] is False and "기록되지 않" in unrecorded["reason"]

    empty = desk_data._levels_kr({**stored, "near_levels": [], "near_levels_truncated": 0},
                                 100.0)["near"]
    assert empty["recorded"] is True and "실제 0건" in empty["reason"]

    broken = desk_data._levels_kr({"error": "level_build_failed:ValueError"}, 100.0)["near"]
    assert broken["recorded"] is False and "level_build_failed:ValueError" in broken["reason"]
    assert broken["reason"] != unrecorded["reason"]


def test_structure_conflict_card_slices_the_shared_disposition_surface_by_symbol():
    """U12 게이트 사유의 화면 소비자 — 원장을 다시 읽지 않고 기존 집계를 심볼로 거른다."""
    desk_data = _desk_data()

    class _Reader:
        def daily_review(self):
            return {"missed": {"structure_conflict": {
                "available": True, "reason": None, "cells_truncated": 0,
                "cells": [
                    {"symbol": "SOLUSDT", "strategy_id": "RF3", "side": "short",
                     "reason": "structure_conflict:held_counter_structure",
                     "label": "되돌린 수평선에 붙어 역방향 진입", "last_event_time": 1_750_000_500.0},
                    {"symbol": "SOLUSDT", "strategy_id": "A", "side": "long",
                     "reason": "structure_conflict:no_room",
                     "label": "가려는 방향 앞에 구조가 너무 가까움", "last_event_time": 1_750_000_400.0},
                    {"symbol": "BTCUSDT", "strategy_id": "S", "side": "short",
                     "reason": "structure_conflict:no_room",
                     "label": "가려는 방향 앞에 구조가 너무 가까움", "last_event_time": 1_750_000_300.0},
                ],
            }}}

    desk_data._CACHE.pop("ins_review", None)
    try:
        out = desk_data._structure_conflict_for_symbol("SOLUSDT", _Reader())
        assert out["available"] is True and out["cells_total"] == 2 and out["reason"] is None
        assert {c["strategy_id"] for c in out["cells"]} == {"RF3", "A"}
        assert {c["reason"]: c["count"] for c in out["codes"]} == {
            "structure_conflict:held_counter_structure": 1,
            "structure_conflict:no_room": 1,
        }
        desk_data._CACHE.pop("ins_review", None)
        # 이 심볼에 0 건이면 "못 읽었다"가 아니라 "읽었고 0 이다"라고 말한다.
        quiet = desk_data._structure_conflict_for_symbol("XRPUSDT", _Reader())
        assert quiet["available"] is True and quiet["cells"] == []
        assert "XRPUSDT" in quiet["reason"] and "0" in quiet["reason"]
    finally:
        desk_data._CACHE.pop("ins_review", None)


# ══ 방향 판독: 진행봉이 영구 기권을 만들지 않는다 ═════════════════════════════════


def _forming_flow_row(tf: str, minutes: int, *, closed_delta, closed_return):
    """1h/4h 진행봉 행 — 진행 값은 preview, 판정 근거는 직전 확정봉."""
    return {
        "tf": tf, "delta_ratio": 0.0, "price_return": 0.0,
        "last_closed": {"window_start_ms": 0, "window_end_ms": 1,
                        "delta_ratio": closed_delta, "price_return": closed_return},
        "state": "forming", "progress_pct": 50.0, "elapsed_min": minutes / 2,
        "target_min": minutes, "age_s": 1.0, "event_clock_valid": True,
    }


def _direction_kwargs(*, up_room: float, down_room: float) -> dict:
    return dict(
        levels={
            "resistances": [{"structural": True, "distance_pct": up_room, "price": 102.0}],
            "supports": [{"structural": True, "distance_pct": -down_room, "price": 99.5}],
        },
        plan=None, regime="추세", funding_rate=None,
        observation_age_min=1.0,
        observation_quality={"data_health": "healthy", "level_book_quality": "valid"},
        regime_meta={"quality": "current", "text": "확정 1h봉 ADX+Hurst"},
    )


def test_direction_read_judges_the_last_closed_bar_when_the_live_bar_is_forming():
    """진행봉 = 영구 ABSTAIN 이던 결함의 도달성 잠금(가드 도달가능성 규칙).

    실측 결함: 1h·4h 의 마지막 행은 거의 항상 forming 이라 flow 기여가 항상 0 → decisive 가
    structure 하나뿐 → 판독이 늘 '보류'. 임계(±0.05)와 분기는 그대로 두고 **재는 대상만**
    직전 확정봉으로 바꾼다.
    """
    desk_data = _desk_data()
    kwargs = _direction_kwargs(up_room=2.0, down_room=0.5)
    long_rows = [_forming_flow_row("1h", 60, closed_delta=0.08, closed_return=0.004),
                 _forming_flow_row("4h", 240, closed_delta=0.09, closed_return=0.006)]

    long_read = desk_data._direction_read({}, long_rows, **kwargs)
    flow = next(g for g in long_read["groups"] if g["id"] == "flow")

    assert long_read["decision"] == "LONG_BIAS"
    assert long_read["evidence_balance"] == 1.5
    assert long_read["decisive_group_count"] == 2
    assert flow["contribution"] == 1.0 and flow["quality"] == "current"
    assert "직전 확정봉 기준" in flow["text"]

    short_rows = [_forming_flow_row("1h", 60, closed_delta=-0.08, closed_return=-0.004),
                  _forming_flow_row("4h", 240, closed_delta=-0.09, closed_return=-0.006)]
    short_read = desk_data._direction_read({}, short_rows, **_direction_kwargs(up_room=0.5, down_room=2.0))
    assert short_read["decision"] == "SHORT_BIAS"
    assert short_read["evidence_balance"] == -1.5

    conflict = desk_data._direction_read(
        {},
        [_forming_flow_row("1h", 60, closed_delta=0.08, closed_return=0.004),
         _forming_flow_row("4h", 240, closed_delta=-0.09, closed_return=-0.006)],
        **kwargs,
    )
    assert conflict["decision"] == "ABSTAIN"
    assert any("충돌" in row for row in conflict["contradictions"])
    assert any("모순" in reason for reason in conflict["abstain_reasons"])


def test_a_bar_whose_closing_millisecond_is_the_fetch_instant_is_still_forming(monkeypatch):
    """astra A4 S0 (2026-09-13): Binance closeTime is the bar's LAST millisecond, CandleBar.close_time is
    close_ms + 1 (exclusive). A fetch at exactly close_ms must not promote the bar to closed — that bar
    would otherwise feed the regression/pivot drawings 1 ms before it exists as a closed bar."""
    desk_data = _desk_data()
    open_ms = 1_788_227_940_000
    close_ms = open_ms + 60_000 - 1
    raw = [[open_ms, "100", "101", "99", "100.5", "10", close_ms, "1005", 12, "6", "603"]]
    monkeypatch.setattr(desk_data.time, "time", lambda: close_ms / 1000.0)
    at_close_ms = desk_data._parse_public_klines(raw, "1m")[0]
    assert at_close_ms["is_closed"] is False and at_close_ms["progress"] < 1.0
    monkeypatch.setattr(desk_data.time, "time", lambda: (close_ms + 1) / 1000.0)
    one_ms_later = desk_data._parse_public_klines(raw, "1m")[0]
    assert one_ms_later["is_closed"] is True and one_ms_later["progress"] == 1.0
    closed = desk_data._rows_to_candles([one_ms_later])
    assert len(closed) == 1 and closed[0].close_time.timestamp() * 1000.0 <= (close_ms + 1)
    assert desk_data._rows_to_candles([at_close_ms]) == ()


def test_forming_bar_without_a_closed_reference_stays_preview_only():
    """직전 확정봉이 없으면(첫 봉·결측) 종전대로 preview — 없는 근거를 지어내지 않는다."""
    desk_data = _desk_data()
    rows = [_forming_flow_row("1h", 60, closed_delta=None, closed_return=None),
            _forming_flow_row("4h", 240, closed_delta=None, closed_return=None)]
    rows[0]["delta_ratio"], rows[0]["price_return"] = 0.08, 0.004
    rows[1]["delta_ratio"], rows[1]["price_return"] = 0.09, 0.006

    read = desk_data._direction_read({}, rows, **_direction_kwargs(up_room=2.0, down_room=0.5))
    flow = next(g for g in read["groups"] if g["id"] == "flow")

    assert flow["quality"] == "provisional" and flow["contribution"] == 0.0
    assert "판독 합산 안 함" in flow["text"]
    assert read["decision"] == "ABSTAIN"


# ══ 지표 계약: 정의 불가는 극단값이 아니라 미확인 ═══════════════════════════════


def test_rsi14_abstains_on_a_flat_window_and_still_saturates_on_a_rally():
    """상승·하락이 둘 다 0 이면 RSI 는 0/0 — 100.0(완전 과매수)로 위장하지 않는다."""
    desk_data = _desk_data()
    assert desk_data._rsi14([100.0] * 30) is None
    assert desk_data._rsi14([100.0 + i for i in range(30)]) == 100.0
    assert desk_data._rsi14([100.0] * 10) is None      # 창 부족은 종전대로 None


def test_gk_variance_refuses_an_inconsistent_raw_bar():
    """봇 organ 과 같은 계약(value >= 0.0): 깨진 raw 봉의 음수 분산은 '낮은 변동성'이 아니다."""
    desk_data = _desk_data()
    assert desk_data._gk_variance({"o": 100.0, "h": 100.5, "l": 100.5, "c": 101.5}) is None
    assert desk_data._gk_variance({"o": 100.0, "h": 101.0, "l": 99.0, "c": 100.5}) > 0.0


def test_engine_perf_uses_the_daily_self_review_win_loss_definition():
    """승/패 정의를 일일 자가복기(scripts/analysis/daily_self_review.py)와 통일한다.

    구 데스크는 ``losses = n - wins`` 라 본전(net-R 0)을 패로 세어 평균 손실을 0 쪽으로
    끌어내렸다 — 같은 원장에서 두 손익비가 나왔다(#12 이원화).
    """
    desk_data = _desk_data()
    perf = desk_data._engine_perf({"exits": [
        {"signal_engine": "A5", "net_r": 1.0, "is_dust": False},
        {"signal_engine": "A5", "net_r": -1.0, "is_dust": False},
        {"signal_engine": "A5", "net_r": 0.0, "is_dust": False},
    ]})["A5"]

    assert perf["n"] == 3
    assert (perf["wins"], perf["losses"], perf["flat"]) == (1, 1, 1)
    assert perf["avg_win_r"] == 1.0 and perf["avg_loss_r"] == -1.0
    assert perf["payoff"] == 1.0
    assert perf["avg_net_r"] == 0.0
    assert perf["expectancy_r"] == perf["avg_net_r"]     # flat 이 있어도 항등 유지
    # 화면도 본전을 숨기지 않는다(승·패만 보여주면 n 과 어긋난다).
    assert "·본전 ${num(x.flat, 0)}" in _ui_source()


# ══ S16-b: 결측 + zero fallback census ════════════════════════════════════════


def test_missing_funding_is_not_coerced_to_zero_but_observed_zero_is_kept():
    missing = desk._costs_block({
        "fees_paid": 2.0,
        "realized_pnl_gross": 10.0,
        "funding_pnl": None,
    })
    observed_zero = desk._costs_block({
        "fees_paid": 2.0,
        "realized_pnl_gross": 10.0,
        "funding_pnl": 0.0,
    })

    assert missing["net_after_costs"] is None
    assert "계측 없음" in missing["net_after_costs_basis"]
    assert observed_zero["funding_pnl"] == 0.0
    assert observed_zero["net_after_costs"] == 8.0


def test_ui_names_missing_and_preserves_observed_zero():
    ui = _ui_source()

    assert "const MISSING_DISPLAY = '— / 계측 없음';" in ui
    assert "function countDisplay(value" in ui and "isNum(value)" in ui
    assert "function calendarMetricDisplay(" in ui
    assert "row.observed_zero === true" in ui
    assert "관측 0" in ui
    assert "unproducedDisplay(" not in ui
    assert "num(a.balance)" in ui
    assert "a.return_pct != null" in ui
    # S07: ``budgetBar`` 는 고정 2R/2R/3R 상한과 함께 제거됐다(상한 없는 게이지 금지). 노출은
    # 이제 값으로 읽히고, 미확인은 여전히 사유와 함께 표시된다.
    assert "function budgetBar(" not in ui
    assert "esc(ex.reason || '노출 미확인')" in ui
    assert "countDisplay(today.fills, '건')" in ui


def test_zero_fallbacks_are_limited_to_explicit_counter_initializers():
    """표시·산술 fallback 0은 금지하고, 카운터·메타데이터 초기값만 allowlist한다."""
    sources = {
        "desk_data.py": Path(desk.__file__).with_name("desk_data.py").read_text(encoding="utf-8"),
        "crypto_desk.py": Path(desk.__file__).read_text(encoding="utf-8"),
        "desk_ui_bundle": _ui_source(),
    }
    pattern = re.compile(
        r"\bor\s+0(?:\.0+)?\b|\|\|\s*0(?:\.0+)?\b|\?\?\s*0(?:\.0+)?\b|"
        r"\.get\([^\n]*,\s*0(?:\.0+)?\)|\.setdefault\([^\n]*,\s*0(?:\.0+)?\)"
    )
    allowed = {
        "queue_state_counts.get(state_kr, 0)": "시나리오 상태 건수 누적",
        "counts.get(q, 0)": "품질별 건수 누적",
        "kinds.get(k, 0)": "아쉬움 유형 건수 누적",
        'kinds.get("premature_stop", 0)': "관측되지 않은 유형 건수 0",
        'kinds.get("missed_runner", 0)': "관측되지 않은 유형 건수 0",
        "queue_count.get(sid, 0)": "전략별 대기 건수 누적",
        "queue_count.get(spec.strategy_id, 0)": "관측된 전략의 대기 건수 조회",
        "situations.get(situation_code, 0)": "관리 상황 건수 누적",
        "actions.get(action_code, 0)": "관리 액션 건수 누적",
        "verdicts.get(verdict, 0)": "백테스트 판정 건수 누적",
        'section.setdefault("omitted_count", 0)': "잘린 컨텍스트 건수 메타데이터 초기값",
    }
    seen = set()
    occurrences = []
    unexpected = []
    for filename, source in sources.items():
        for line_number, line in enumerate(source.splitlines(), start=1):
            if not pattern.search(line):
                continue
            matched = [fragment for fragment in allowed if fragment in line]
            if matched:
                seen.update(matched)
                occurrences.append(f"{filename}:{line_number}")
            else:
                unexpected.append(f"{filename}:{line_number}: {line.strip()}")

    assert unexpected == []
    assert seen == set(allowed)
    assert len(occurrences) == len(allowed) == 11


# ── 엣지 패밀리 라벨 (S08) — 데스크가 영어 원값을 노출하지 않는지 ──


def test_every_strategy_family_has_a_korean_desk_label() -> None:
    """``_FAMILY_KR`` 은 ``StrategyFamily`` 전수를 덮어야 한다.

    ``strategy_roster`` 는 ``_FAMILY_KR.get(spec.family, spec.family)`` 로 읽으므로 키가 하나만
    빠져도 화면에 영어 원값(``trend_continuation_expansion``)이 조용히 새어 나온다 — 라벨 사전은
    한글 전용 계약이다(_WEAPON_KR 과 같은 규율). 반대로 폐기된 구 10 종 문자열이 남아 있으면
    "그 패밀리가 아직 있다"는 거짓 정보가 된다.
    """
    import sys

    sys.path.insert(0, "scripts/ops")
    import desk_data

    from auto_trade.app.composition import discover_weapon_manifests
    from auto_trade.strategies.spec import StrategyFamily

    declared = {item.value for item in StrategyFamily}
    assert set(desk_data._FAMILY_KR) == declared
    assert all(label.strip() for label in desk_data._FAMILY_KR.values())

    # 실제 무기고가 선언한 패밀리도 전부 라벨을 얻는다(폴백 0).
    for manifest in discover_weapon_manifests():
        assert manifest.spec.family in desk_data._FAMILY_KR, manifest.strategy_id


# ── 조회는 저장 계약을 바꾸지 않는다 (A2 검수 S1 #12) ──


def _v1_calibration_db(path):
    """v1 계약 · 증거 0행인 저장소 — 쓰기 저장소 생성자가 v2 로 rebind 하던 바로 그 상태."""
    import sqlite3

    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE calibration_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.executemany(
            "INSERT INTO calibration_metadata (key, value) VALUES (?, ?)",
            (
                ("calibration_code_digest", "calibration-model-v1"),
                ("calibration_config_digest", "0" * 64),
            ),
        )
        connection.execute(
            "CREATE TABLE calibration_transitions (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "strategy_id TEXT, regime TEXT, side TEXT, style TEXT, state TEXT, observed_at TEXT)"
        )
    return path


def test_self_improvement_get_leaves_the_v1_stores_byte_identical(tmp_path, monkeypatch):
    """A2 검수 S1 #12: ``/api/self_improvement`` GET → ``graduation_queue`` 가 **쓰기 가능한**
    저장소 생성자를 불러, 학습 DB 가 있고 calibration 이 v1·증명 0행이면 페이지 조회만으로
    스키마 설치 + v2 metadata 재결속이 일어났다. 조회는 파일을 그대로 남겨야 한다."""
    import hashlib
    import sqlite3
    import sys

    sys.path.insert(0, "scripts/ops")
    import desk_data

    calibration_db = _v1_calibration_db(tmp_path / "calibration.sqlite3")
    learning_db = tmp_path / "learning.sqlite3"
    with sqlite3.connect(learning_db) as connection:
        connection.execute(
            "CREATE TABLE graduation_proposals (proposal_key TEXT PRIMARY KEY, "
            "strategy_id TEXT NOT NULL, regime TEXT NOT NULL, side TEXT NOT NULL, "
            "style TEXT NOT NULL, current_state TEXT NOT NULL, proposed_state TEXT NOT NULL, "
            "eligible INTEGER NOT NULL, as_of TEXT NOT NULL, recorded_at TEXT NOT NULL, "
            "payload_json TEXT NOT NULL)"
        )
    monkeypatch.setattr(desk_data, "_GRAD_CALIBRATION_DB", calibration_db)
    monkeypatch.setattr(desk_data, "_GRAD_LEARNING_DB", learning_db)
    desk_data._CACHE.pop("graduation_queue", None)

    def digest(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    before = {path: digest(path) for path in (calibration_db, learning_db)}
    payload = desk_data.graduation_queue()
    assert payload["available"] is True, payload
    after = {path: digest(path) for path in (calibration_db, learning_db)}
    assert after == before, "조회가 저장 파일을 바꿨습니다 — GET 에 쓰기 capability 가 남아 있습니다"
    # WAL/저널 부산물도 남기지 않는다(mode=ro 는 저널 파일 자체를 만들지 않는다).
    assert not list(tmp_path.glob("*.sqlite3-wal")) and not list(tmp_path.glob("*.sqlite3-shm"))


def test_the_graduation_read_path_holds_no_writable_store_constructor():
    """생산자만 고치고 소비자를 놔두지 않는다(§3-O①) — 쓰기 생성자가 다시 들어오면 실패한다."""
    import sys

    sys.path.insert(0, "scripts/ops")
    import desk_data

    source = inspect.getsource(desk_data.graduation_queue)
    # 호출(괄호)만 잠근다 — 설명 주석은 그 클래스 이름을 계속 언급해야 한다.
    assert "SqliteCalibrationStore(" not in source
    assert "SqliteGraduationProposalStore(" not in source
    assert "read_graduation_proposals" in source


def test_the_readonly_graduation_reader_quotes_the_proposal_under_the_live_contract(
    tmp_path, monkeypatch
):
    """조회 전용 경로도 **현행 계약 digest 로 필터**한다 — 쓰기 저장소와 같은 판정."""
    from auto_trade.research.learn import calibration as calibration_mod
    from dashboard.crypto_reader import read_graduation_proposals
    from tests.auto_trade.research.learn.test_graduation_proofs import _config

    desk_data, store, _ = _graduation_fixture(tmp_path, monkeypatch)
    learning_db = desk_data._GRAD_LEARNING_DB

    # 기본 config 로는 테스트 config 로 만든 제안이 구계약이라 걸러지고, 걸러낸 건수를 말한다.
    rows, ok, reason = read_graduation_proposals(learning_db)
    assert ok and rows == [] and "1건 제외" in reason

    # 봇과 같은 dial 로 맞추면 같은 제안이 그대로 인용된다(재판정 0).
    # 설정 객체를 **먼저** 만든 뒤 패치한다 — ``_config`` 자체가 이 심볼을 부르므로 순서가 바뀌면
    # 무한 재귀가 된다.
    bot_config = _config()
    monkeypatch.setattr(calibration_mod, "CalibrationConfig", lambda: bot_config)
    rows, ok, reason = read_graduation_proposals(learning_db)
    assert ok and reason is None
    assert [row.proposed_state for row in rows] == ["armed_tiered"]
    assert rows[0].eligible is True
    assert rows[0].config_digest == store.config_digest


def test_a_missing_learning_db_is_a_reason_not_a_silent_empty_queue(tmp_path):
    from dashboard.crypto_reader import read_graduation_proposals

    rows, ok, reason = read_graduation_proposals(tmp_path / "absent.sqlite3")
    assert rows == [] and ok is False and reason




def test_concurrent_scenario_panel_reads_the_u6_contract_not_the_membership_weight(
        tmp_path, monkeypatch):
    """동시 시나리오 패널의 주 수치 = evidence_share + status/dwell (astra 검수 17번).

    구 배선은 `weight`(그 tick 의 membership 지지율)만 그렸다. weight 는 갱신 주기도 종결 여부도
    말해주지 못해, TTL 로 만료된 가설이 계속 25% 로 보였다. weight 는 2차 정보로만 남긴다.
    """
    ui = _ui_source()
    for needle in (
        "isNum(h.evidence_share)",                 # 주 수치 = 근거 비중
        "% 근거 비중",
        "hypothesisStatus[h.status]",              # 상태축(후보/주도/교체/종결)
        "expired:'만료 종결',invalidated:'무효 종결'",
        "isNum(h.dwell_cycles)",                   # 얼마나 유지됐나
        "h.closed_at?' · 종결 ",                   # 종결 시각(closed_at)
        "h.not_probability!==false",               # "확률 아님" 표기는 payload 에서 온다
        "당시 지지율 ",                             # weight = 2차 컬럼(라벨 명시)
    ):
        assert needle in ui, f"동시 시나리오 U6 배선 누락: {needle}"
    # weight 가 더는 헤더의 주 수치가 아니다(구 문자열 자체가 사라졌다).
    assert "isNum(h.weight)?(100*Number(h.weight)).toFixed(1)+'% 근거'" not in _ui_script()

    # 소비자 배선 확인: 화면이 읽는 키를 생산자(ScenarioHypothesis.payload)가 실제로 낸다.
    # desk_data.market_decision_read_model 은 저장된 payload 를 dict(item, ...) 로 그대로 넘긴다.
    from dataclasses import replace
    from datetime import timedelta

    from auto_trade.setup.materializer import build_hypothesis_set
    from auto_trade.setup.weights import update_hypothesis_weights
    from tests.auto_trade.setup.test_hypothesis_set import NOW, market, opinions

    settled = update_hypothesis_weights(
        build_hypothesis_set(market(), opinions(), previous=(), decision_at=NOW),
        market(), now=NOW)
    settled = update_hypothesis_weights(settled, market(), now=NOW + timedelta(seconds=45))
    payload = next(item for item in settled if item.status == "active").payload()
    assert {"evidence_share", "status", "dwell_cycles", "not_probability", "closed_at",
            "weight"} <= set(payload)
    assert payload["not_probability"] is True
    assert isinstance(payload["evidence_share"], float) and isinstance(payload["dwell_cycles"], int)
    closed = update_hypothesis_weights(settled, replace(market(), as_of=NOW + timedelta(minutes=6)),
                                       now=NOW + timedelta(minutes=6))[0].payload()
    assert closed["status"] == "expired" and closed["closed_at"] is not None

    # 그리고 그 키들이 실제 read model 을 통과한다(생산자→소비자 왕복, 문자열 대조 아님).
    import sys

    sys.path.insert(0, "scripts/ops")
    import desk_data

    from auto_trade.storage.scenario_store import SqliteScenarioStore

    scenario_path = tmp_path / "runtime.db"
    monkeypatch.setattr(desk_data, "_SNAPSHOT_DB", tmp_path / "obs.db")
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", scenario_path)
    visible = NOW + timedelta(minutes=1)
    store = SqliteScenarioStore(scenario_path, knowledge_clock=lambda: visible)
    store.record_hypotheses("BTCUSDT", settled, as_of=NOW + timedelta(seconds=45))
    store.close()
    shown = desk_data.market_decision_read_model("BTCUSDT", as_of=visible)["hypotheses"]
    assert shown and {"evidence_share", "status", "dwell_cycles", "not_probability", "closed_at",
                      "weight"} <= set(shown[0])
    # 엔진 내부 기억은 브라우저로 나가지 않는다(패널이 읽지 않는 수십 행짜리 원장).
    assert not any({"evidence_ledger", "evidence_gate"} & set(item) for item in shown)


# ══ U5 자체 추정 청산 분포 — 화면이 "추정"임을 못 숨기게 잠근다 ═══════════════
#   그림(격자)은 source-evidence 시리즈로 이미 오고, 이 패널이 더하는 것은 ①가정 목록
#   ②봉인 후 실측 채점 ③"원장이 아님·분모는 표본" 문구다. 셋 다 없으면 화면이 추정을
#   실제 청산처럼 읽히게 만든다 — 그래서 셋 다 계약으로 잠근다.

_U5_NOW = datetime(2026, 9, 13, 12, 0, tzinfo=timezone.utc)


def _u5_estimate(cells=1, *, status="estimated", reason="assumption_conditional_estimate"):
    from auto_trade.market_data.liquidation_estimate import (
        SIDE_LONG_LIQ,
        LiquidationCell,
        LiquidationEstimate,
    )

    made = tuple(
        LiquidationCell(
            venue="binance_usdm", symbol="BTCUSDT", side=SIDE_LONG_LIQ,
            price_bin_low=99_000.0 + index * 100, price_bin_high=99_100.0 + index * 100,
            leverage_bucket="mid_10_25x", expected_notional=1_000_000.0 - index,
            confidence=0.5, created_at=_U5_NOW, available_at=_U5_NOW,
            asof_decision_time=_U5_NOW, source_receipt_ids=(),
            decay_half_life_seconds=28800.0,
        )
        for index in range(cells)
    )
    return LiquidationEstimate(
        symbol="BTCUSDT", venue="binance_usdm", decision_at=_U5_NOW, mark=100_000.0,
        cells=made,
        assumptions={
            "declaration": "ASSUMPTION-CONDITIONAL ESTIMATE.",
            "leverage_prior": {"version": "engineering_prior_v1_major",
                               "basis": "engineering_prior_unverified"},
            "maintenance_bracket": {"source": "port", "basis": "unverified_flat_single_tier"},
            "policy": {"decay": {"half_life_seconds": 28800.0}},
        },
        policy_version="liquidation_estimate_v1", status=status, reason=reason,
    )


def _u5_desk_data(tmp_path, monkeypatch):
    import sys

    sys.path.insert(0, "scripts/ops")
    import desk_data

    path = tmp_path / "liquidation_estimates.sqlite3"
    monkeypatch.setattr(desk_data, "_LIQUIDATION_ESTIMATES_DB", path)
    return desk_data, path


def test_the_liquidation_estimate_panel_carries_its_assumptions_and_its_scorecard(
    tmp_path, monkeypatch
):
    from auto_trade.storage.liquidation_estimates import SqliteLiquidationEstimateStore
    from auto_trade.market_data.liquidation_estimate import (
        FORCE_ORDER_DENOMINATOR_BASIS,
        LiquidationEstimateEvaluation,
    )

    desk_data, path = _u5_desk_data(tmp_path, monkeypatch)
    sealed = _U5_NOW + timedelta(seconds=1)
    store = SqliteLiquidationEstimateStore(path, knowledge_clock=lambda: sealed)
    estimate = _u5_estimate(cells=3)
    digest = store.record(estimate, available_at=sealed)
    store.record_evaluation(
        LiquidationEstimateEvaluation(
            estimate_digest=digest, symbol="BTCUSDT", decision_at=_U5_NOW, horizon_seconds=3600,
            evaluated_at=_U5_NOW + timedelta(hours=1), prints_observed=4, prints_notional=800_000.0,
            captured_notional=200_000.0, capture_ratio=0.25, topk=5, topk_precision=0.2,
            topk_recall=0.25, price_err_atr_median=0.8, brier=0.4, sampling_saturation=4 / 3600,
        )
    )
    store.close()

    payload = desk_data.liquidation_estimate_read_model(
        "BTCUSDT", as_of=_U5_NOW + timedelta(hours=2)
    )
    assert payload["schema"] == "desk_liquidation_estimate.v1"
    assert payload["available"] is True and payload["status"] == "estimated"
    assert payload["cell_count"] == 3
    # 가정이 화면까지 온다 — 개수만이 아니라 경로·값 전부.
    paths = {row["path"] for row in payload["assumptions"]}
    assert "leverage_prior.version" in paths
    assert "maintenance_bracket.basis" in paths
    assert "policy.decay.half_life_seconds" in paths
    assert payload["assumption_count"] == len(payload["assumptions"]) >= 5
    # 그리고 "실제 청산 원장이 아님 · 분모는 표본" 문구가 payload 에 박혀 있다.
    assert "실제 청산 원장이 아니" in payload["not_a_ledger"]
    assert "표본" in payload["denominator_note"]
    summary = payload["evaluation_summary"]
    assert len(summary) == 1
    assert summary[0]["horizon_seconds"] == 3600
    assert summary[0]["scored"] == 1
    assert summary[0]["capture_ratio_mean"] == pytest.approx(0.25)
    assert summary[0]["denominator_basis"] == FORCE_ORDER_DENOMINATOR_BASIS


def test_a_refused_surface_shows_its_reason_instead_of_an_empty_panel(tmp_path, monkeypatch):
    from auto_trade.storage.liquidation_estimates import SqliteLiquidationEstimateStore

    desk_data, path = _u5_desk_data(tmp_path, monkeypatch)
    sealed = _U5_NOW + timedelta(seconds=1)
    store = SqliteLiquidationEstimateStore(path, knowledge_clock=lambda: sealed)
    store.record(
        _u5_estimate(cells=0, status="refused", reason="maintenance_bracket_table_missing"),
        available_at=sealed,
    )
    store.close()
    payload = desk_data.liquidation_estimate_read_model(
        "BTCUSDT", as_of=sealed + timedelta(minutes=1)
    )
    assert payload["status"] == "refused"
    assert payload["estimate_reason"] == "maintenance_bracket_table_missing"
    assert payload["evaluation_summary"] == []


def test_a_missing_estimate_store_is_named_not_rendered_as_zero(tmp_path, monkeypatch):
    desk_data, _ = _u5_desk_data(tmp_path, monkeypatch)
    payload = desk_data.liquidation_estimate_read_model("BTCUSDT", as_of=_U5_NOW)
    assert payload["available"] is False
    assert payload["reason"] == "liquidation_estimate_history_not_recorded"
    assert payload["cell_count"] == 0 and payload["assumptions"] == []


def test_the_watch_heatmap_section_separates_our_estimate_from_a_vendor_model():
    ui = _ui_source()
    for needle in (
        "const heatmapMetrics=['liquidation_heatmap_model1','liquidation_estimate_v1']",
        "liquidation_estimate_v1:'자체 추정 청산 분포'",
        "estimate:'자체 추정(가정 조건부)'",
        "model:'공급자 추정 모델'",
        "function liquidationEstimateNote()",
        "renderSourceEvidence(j.source_evidence,j.symbol,j.liquidation_estimate)",
        "desk_liquidation_estimate.v1",
        "봉인 후 실측 채점",
        "포착률 분모는 표본 스트림이라 전체 청산량 대비 비율이 아닙니다",
        "자체 추정 이력 미확인",
        "기본값으로 대체하지 않습니다",
    ):
        assert needle in ui, needle
    # 두 종류가 한 캔버스를 쓰되 라벨에서 출처가 먼저 나온다.
    assert (
        "const heatOrigin=row=>row.identity.metric==='liquidation_estimate_v1'"
        "?'자체 추정':'공급자 모델'"
    ) in ui
    assert "const heatLabel=row=>`${heatOrigin(row)}" in ui
