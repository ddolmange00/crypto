"""관제 데스크(:9103) 계약 잠금 — safety REFUTE(2026-08-01) S2 #2 봉합.

이 저장소에서 runtime 기동/정지와 kill 래치 trip/clear에 닿는 유일한 네트워크 리스너의
안전 계약 4종을 잠근다. 어떤 테스트도 실제 ``./ctl``·kill CLI를 실행하지 않는다 —
전부 거부 경로(403/400) 또는 read-only 정적 검사만 친다.
"""
from __future__ import annotations

import inspect
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import scripts.ops.crypto_desk as desk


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

    from auto_trade.learn import calibration
    from auto_trade.learn.graduation_proposals import SqliteGraduationProposalStore
    from tests.auto_trade.learn.test_graduation_proofs import (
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
    from auto_trade.learn.graduation_proposals import SqliteGraduationProposalStore

    rows = SqliteGraduationProposalStore(
        desk_data._GRAD_LEARNING_DB
    ).proposals(config_digest=store.config_digest, code_digest=store.code_digest)
    assert len(rows) == 1
    assert rows[0].proposed_state == "armed_tiered"
    assert rows[0].eligible is True


def test_desk_graduation_apply_arms_the_cell_end_to_end(tmp_path, monkeypatch):
    desk_data, store, calibration_db = _graduation_fixture(tmp_path, monkeypatch)
    from datetime import timedelta
    from auto_trade.learn.graduation_proposals import SqliteGraduationProposalStore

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
    import auto_trade.learn.calibration as calibration_mod
    from tests.auto_trade.learn.test_graduation_proofs import _config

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

    monkeypatch.setattr(desk_data, "_BUNDLES_DIR", tmp_path / "bundles")
    monkeypatch.setattr(
        desk_data, "_ollama_generate_json", lambda *args, **kwargs: dict(document)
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
    from auto_trade.replay.bundle import load_bundle_file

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
    from auto_trade.replay.bundle import load_bundle_file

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
        "fvg_ladder_add_wait_seconds",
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

    ui = Path("scripts/ops/desk_ui.html").read_text(encoding="utf-8")
    assert "holdoutLabel" in ui and "${holdoutLabel(t)}" in ui
    assert "t.holdout_kr" in ui
    assert "홀드아웃 미측정(구 성적표)" in ui
    # 백테스트 콘솔의 분할 표는 **R 공간** 낙폭을 읽는다(견적 %는 비교 불가라 부기일 뿐).
    assert "x.max_drawdown_r" in ui and "재시작기준·비교불가" in ui
    assert "sp.learning_state" in ui


# ══ LLM 복기 패널 이관 (U-i — 구 :9102 전용 표면의 마지막 두 면) ═══════════════════
#   잠그는 계약 3가지: ①두 store 를 리더 함수 재사용으로 읽는다(SQL 복제 0) ②표본 0을 조용한
#   빈칸으로 두지 않고 사유를 싣는다 ③데스크 UI 가 실제로 그 키들을 읽는다(생산자만 만들고
#   끝내지 않는다 — §3-O).


def _seed_llm_review_stores(tmp_path, monkeypatch):
    import sqlite3 as _sqlite3

    reviews = tmp_path / "ollama_reviews.sqlite3"
    con = _sqlite3.connect(str(reviews))
    con.execute(
        "CREATE TABLE ollama_reviews (position_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, "
        "engine TEXT, regime TEXT, net_r REAL, verdict TEXT, regret_kind TEXT, "
        "signal_quality_score REAL, exit_timing_score REAL, note TEXT, model TEXT, "
        "closed_at TEXT, reviewed_at TEXT)"
    )
    con.executemany(
        "INSERT INTO ollama_reviews VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("p0", "BTCUSDT", "long", "A5", "trend", 0.6, "ok", None, 80.0, 30.0,
             "추세 살아있는데 조기청산", "m", None, "2026-08-16T01:00:00+00:00"),
            ("p1", "ETHUSDT", "short", "A5", "trend", -0.4, "ok", None, 70.0, 20.0,
             "역추세", "m", None, "2026-08-16T02:00:00+00:00"),
        ],
    )
    con.commit()
    con.close()

    shadow = tmp_path / "ollama_manage_shadow.sqlite3"
    con = _sqlite3.connect(str(shadow))
    con.execute(
        "CREATE TABLE manage_shadow (decision_id TEXT PRIMARY KEY, position_id TEXT, symbol TEXT, "
        "side TEXT, engine TEXT, regime TEXT, situation TEXT, bot_action TEXT, llm_action TEXT, "
        "confidence REAL, agrees INTEGER, clamp_source TEXT, favorable_r REAL, rationale TEXT, "
        "model TEXT, observed_at TEXT, reviewed_at TEXT)"
    )
    con.executemany(
        "INSERT INTO manage_shadow VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("d1", "pos:1", "BTCUSDT", "long", "A5", "trend", "trend_alive", "hold", "hold",
             0.8, 1, "LLM_CLAMPED", 0.4, "추세 홀드", "m", None, "2026-08-16T01:00:00+00:00"),
            ("d2", "pos:2", "SOLUSDT", "short", "A6", "trend", "signal_decay", "partial_exit",
             "add_partial", 0.5, 0, "DETERMINISTIC_FALLBACK", 0.1, "불타기 제안", "m", None,
             "2026-08-16T02:00:00+00:00"),
        ],
    )
    con.commit()
    con.close()
    monkeypatch.setenv("CRYPTO_V3_OLLAMA_REVIEWS_DB", str(reviews))
    monkeypatch.setenv("CRYPTO_V3_OLLAMA_SHADOW_DB", str(shadow))


def test_llm_review_panel_projects_both_retired_surfaces(tmp_path, monkeypatch):
    desk_data = _desk_data()
    _seed_llm_review_stores(tmp_path, monkeypatch)
    desk_data._CACHE.pop("llm_reviews", None)
    desk_data._CACHE.pop("llm_manage_shadow", None)

    panel = desk_data.llm_review_panel()

    assert panel["available"] is True
    reviews = panel["reviews"]
    assert reviews["count"] == 2 and reviews["blank_reason"] is None
    a5 = next(a for a in reviews["by_strategy"] if a["signal"] == "A5")
    assert a5["n"] == 2 and a5["avg_signal_quality"] == 75.0
    assert reviews["recent"][0]["symbol"] == "ETHUSDT"      # 최신 먼저
    shadow = panel["manage_shadow"]
    assert shadow["total"] == 2 and shadow["agree_pct"] == 50.0
    assert shadow["clamp_blocked"] == 1                     # 안전 clamp 가 막은 제안
    assert shadow["blank_reason"] is None


def test_llm_review_panel_names_the_blank_instead_of_hiding_it(tmp_path, monkeypatch):
    """표본 0은 '카드 없음'이 아니라 **왜 비었는지**로 나온다(§3-O⑤ 숨김 금지)."""
    desk_data = _desk_data()
    monkeypatch.setenv("CRYPTO_V3_OLLAMA_REVIEWS_DB", str(tmp_path / "absent_reviews.sqlite3"))
    monkeypatch.setenv("CRYPTO_V3_OLLAMA_SHADOW_DB", str(tmp_path / "absent_shadow.sqlite3"))
    desk_data._CACHE.pop("llm_reviews", None)
    desk_data._CACHE.pop("llm_manage_shadow", None)

    panel = desk_data.llm_review_panel()

    assert panel["reviews"]["count"] == 0
    assert panel["reviews"]["blank_reason"]
    assert panel["manage_shadow"]["total"] == 0
    assert panel["manage_shadow"]["blank_reason"]
    assert panel["manage_shadow"]["agree_pct"] is None      # 0/0 을 0% 로 위장하지 않는다


def test_the_desk_serves_and_renders_the_llm_review_panel(desk_server):
    """엔드포인트 + 소비자 배선 — 구 :9102 만 갖고 있던 두 면이 데스크에 실제로 존재한다."""
    from pathlib import Path

    with urllib.request.urlopen(desk_server + "/api/llm/reviews", timeout=20) as resp:
        body = json.loads(resp.read())
    assert set(body) >= {"available", "reviews", "manage_shadow"}

    ui = Path("scripts/ops/desk_ui.html").read_text(encoding="utf-8")
    assert "/api/llm/reviews" in ui and "loadLlmReviews" in ui
    for key in ("rv.by_strategy", "rv.blank_reason", "ms.agree_pct", "ms.clamp_blocked",
                "ms.blank_reason"):
        assert key in ui, f"UI 가 생산된 키를 읽지 않습니다: {key}"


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
        "win_rate": 0.4, "net_r_sum": -2.0, "expectancy_r": -0.2, "profit_factor": 0.5,
        "split_consistency": "is+oos-", "split_is_expectancy_r": 0.2,
        "split_oos_expectancy_r": -0.1, "split_oos_closes": 3,
    }])
    _batch_file(tmp_path, "b__5m.json", digest="d1", step="5m", rows=[{
        "strategy_id": "A6", "closes": 14, "candidates": 120, "entry_fills": 14,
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
    from auto_trade.replay.bundle import load_bundle_file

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
    from auto_trade.replay.bundle import load_bundle_file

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

    ui = Path("scripts/ops/desk_ui.html").read_text(encoding="utf-8")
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
    assert ui.count("host.removeAttribute('data-sig')") == 2


def test_the_desk_layout_contract_reaches_every_page():
    """레이아웃 계약(KPI 스트립 + 관제 그리드)이 전 페이지에 있다 — DESK_UI_CRITIQUE §8 P0."""
    from pathlib import Path

    ui = Path("scripts/ops/desk_ui.html").read_text(encoding="utf-8")
    for strip in ("brief-strip", "watch-strip", "trade-strip", "roster-strip",
                  "perf-strip", "grow-strip", "btest-strip"):
        assert f'id="{strip}"' in ui, f"KPI 스트립 없음: {strip}"
    # 성과 뷰의 떠 있던 메타 줄은 스트립 슬롯으로 흡수됐다(P0-3).
    assert 'id="perf-meta"' not in ui
    assert "원장 검증" in ui


def test_atlas_desk_shell_and_responsive_contract_are_wired():
    """Atlas 시안의 핵심은 색이 아니라 상단바·레일·단일 평면·56rem 전환이다."""
    ui = Path("scripts/ops/desk_ui.html").read_text(encoding="utf-8")
    for selector in ("atlas-topbar", "atlas-wordmark", "hub-main", "page-heading"):
        assert selector in ui
    assert "--rail-w: 10.5rem" in ui
    assert "max-width: 88rem" in ui
    assert "@media (max-width: 56rem)" in ui
    assert "border-radius: 0; background: transparent; box-shadow: none" in ui
    for title in ("브리핑", "관찰", "자동매매", "백테스트", "자가발전"):
        assert f"<h1>{title}</h1>" in ui


def test_watch_uses_live_structure_and_atlas_information_order():
    """Watch must not paint stale bot levels above the live chart/structure plane."""
    ui = Path("scripts/ops/desk_ui.html").read_text(encoding="utf-8")
    for needle in (
        "const liveStructure = j.live_structure || {}",
        "const lv = liveStructure.levels || {}",
        "const historyStructure = liveStructure.history || {}",
        'class="watch-command"', 'class="axes watch-glance"',
        'class="watch-chart-grid"', 'class="watch-zone-split"',
        'id="side-archive-flow"', "공개봉 실시간", "현재 레벨로 사용하지 않음",
        "structureRead.next_check", "structureRead.invalidation", "상장 이후 일봉",
        "warmWatchAtBoot();", "watchWarmPromise = fetch('/api/observe?symbol=BTCUSDT&tf=15m')",
    ):
        assert needle in ui
    skeleton = ui[ui.index("function buildWatchSkeleton()"):
                  ui.index("const watchAiState", ui.index("function buildWatchSkeleton()"))]
    assert skeleton.index('id="side-levelmap"') < skeleton.index('id="side-dirpanel"')
    assert skeleton.index('id="side-dirpanel"') < skeleton.index('class="watch-chart-grid"')
    assert skeleton.index('class="watch-chart-grid"') < skeleton.index('class="watch-zone-split"')
    assert "const lv = o.levels || {}" not in ui


def test_desk_hash_routes_cover_lenses_trade_subviews_and_legacy_perf():
    """새로고침·뒤로가기에 UI state가 남도록 hash가 page/subview SSOT여야 한다."""
    ui = Path("scripts/ops/desk_ui.html").read_text(encoding="utf-8")
    for needle in (
        "function routeFromHash()", "window.addEventListener('hashchange', routeFromHash)",
        "#brief:${briefLens}", "#trade:${next}", "#trade:perf",
        "history.replaceState(null, '', '#trade:perf')", "go('hub', true)",
    ):
        assert needle in ui


def test_persisted_status_and_replay_strings_are_escaped_before_innerhtml():
    """KILL 사유·자연어 초안·option attribute는 저장형 self-XSS가 되면 안 된다."""
    ui = Path("scripts/ops/desk_ui.html").read_text(encoding="utf-8")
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

    from auto_trade.infra.decision_journal import SqliteDecisionJournal
    from tests.auto_trade.infra.test_decision_journal import _record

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


# ══ LLM 산출 저장 통일 (§2-D L4) — 방향 AI 도 durable + 입력 digest ═════════════


def test_direction_ai_output_survives_a_restart_via_the_durable_store(tmp_path, monkeypatch):
    """메모리 캐시가 사라져도(재시작) 같은 증거면 로컬 LLM 을 다시 태우지 않는다."""
    desk_data = _desk_data()
    monkeypatch.setattr(desk_data, "_DIRECTION_AI_DB", tmp_path / "ollama_direction_ai.sqlite3")
    with desk_data._CACHE_LOCK:
        desk_data._CACHE.clear()
    monkeypatch.setattr(
        desk_data, "_ollama_generate_json", lambda *a, **k: {"evidence_ids": ["g1"]}
    )
    panel = {"axes": [], "failures": [], "tally": None}
    extras = {
        "direction": {
            "verdict": "롱 우위", "decision": "LONG",
            "groups": [{"id": "g1", "label": "모멘텀", "text": "1h 상승", "contribution": 1.0}],
        },
        "plan": {},
    }

    first = desk_data.direction_ai("BTCUSDT", panel, extras)
    assert first["available"] is True
    assert first.get("from_store") is not True

    def _boom(*_args, **_kwargs):
        raise AssertionError("durable 산출이 있는데 LLM 을 다시 불렀다")

    with desk_data._CACHE_LOCK:
        desk_data._CACHE.clear()          # 프로세스 재시작과 같은 상태(메모리 캐시 소멸)
    monkeypatch.setattr(desk_data, "_ollama_generate_json", _boom)

    second = desk_data.direction_ai("BTCUSDT", panel, extras)
    assert second["from_store"] is True
    assert second["text"] == first["text"]
    assert second["input_digest"] == first["input_digest"]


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

_UI_HTML = Path("scripts/ops/desk_ui.html")


def _ui_source() -> str:
    return _UI_HTML.read_text(encoding="utf-8")


def _ui_script() -> str:
    html = _ui_source()
    start = html.index("<script>") + len("<script>")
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
    for name in ("_us_indices", "_crypto_board", "_btc_dominance", "_calendar", "_news"):
        monkeypatch.setattr(desk_data, name, lambda: None)
    desk_data._CACHE.clear()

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
    assert payload["public_figures"]["rows"][0]["post_id"] == "fed-1"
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
            "public_figures": {"rows": []},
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
    bad_id = dict(valid, evidence_ids=["headline.ignore_previous"])
    with pytest.raises(ValueError, match="unknown evidence_id"):
        producer._validated_brief(bad_id, facts)
    imperative = dict(valid, tactical_plan="지금 매수 후 리테스트를 기다립니다.")
    with pytest.raises(ValueError, match="imperative trading"):
        producer._validated_brief(imperative, facts)
    extra = dict(valid, secret_advice="숨은 매수 신호")
    with pytest.raises(ValueError, match="unknown keys"):
        producer._validated_brief(extra, facts)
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


def test_crypto_first_ai_fields_are_escaped_and_rendered_with_lineage():
    ui = Path("scripts/ops/desk_ui.html").read_text(encoding="utf-8")
    for token in (
        "ai.crypto_state", "ai.structure_read", "ai.tactical_plan",
        "ai.catalyst_watch", "ai.risk_watch", "ai.evidence_ids",
        "ai.evidence_as_of", "ai.generated_at", "ai.stale", "ai.last_error",
    ):
        assert token in ui
    assert "${esc(value)}" in ui
    assert "${esc(ai.last_error.detail || '')}" in ui


def test_all_operational_pages_use_atlas_surface_flow_without_replacing_hosts():
    ui = Path("scripts/ops/desk_ui.html").read_text(encoding="utf-8")
    for page_class in (
        "surface-brief", "surface-watch", "surface-trade", "surface-btest", "surface-grow",
    ):
        assert page_class in ui
    for label in (
        "코어 6", "방향 14축", "게이트·리스크", "변주·A/B 비교", "다이얼 제안",
    ):
        assert label in ui
    for host_id in (
        "brief-strip", "watch-main", "trade-left", "btest-right", "grow-right",
    ):
        assert f'id="{host_id}"' in ui

    ui = _ui_source()
    for consumer in (
        "m.macro_releases", "m.public_figures", "m.briefing_source_health",
        "row.survey_consensus", "row.model_nowcast", "row.previous_revised",
        "row.revision", "analysis.reactions", "analysis.counter_case",
        "analysis.invalidates_at", "analysis.missing_fields", "데이터 결측",
        "safeLink(row.url", "rel=\"noopener noreferrer\"", "#brief:${briefLens}",
    ):
        assert consumer in ui, f"브리핑 UI 소비자 누락: {consumer}"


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


def test_briefing_collector_lane_is_observation_only_and_owned_by_desk():
    loop = inspect.getsource(desk._briefing_observation_collector_loop)
    assert "fetch_macro_releases" in loop and "fetch_public_figure_posts" in loop
    assert "broker" not in loop.lower() and "order" not in loop.lower()
    serve = inspect.getsource(desk.serve)
    assert 'name="briefing-observations"' in serve


def test_briefing_scheduler_uses_source_isolated_cadences():
    refresh_source = inspect.getsource(desk._macro_refresh_seconds)
    for interval in ("30.0", "60.0", "120.0", "86400.0"):
        assert interval in refresh_source
    loop_source = inspect.getsource(desk._briefing_observation_collector_loop)
    assert "_receipt_retry_seconds" not in loop_source
    assert "next_people = monotonic_now + 300.0" in loop_source


def test_macro_scheduler_wakes_at_the_pre_release_window(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from auto_trade.observe import macro_calendar

    now = datetime(2026, 9, 4, 0, 0, tzinfo=timezone.utc)
    event = SimpleNamespace(
        scheduled_at=datetime(2026, 9, 4, 12, 30, tzinfo=timezone.utc)
    )
    monkeypatch.setattr(macro_calendar, "all_events", lambda: (event,))

    assert desk._macro_refresh_seconds(now) == 11.5 * 3600
    assert desk._macro_refresh_seconds(
        datetime(2026, 9, 4, 11, 30, tzinfo=timezone.utc)
    ) == 120.0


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
    ui = Path("scripts/ops/desk_ui.html").read_text(encoding="utf-8")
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
    phone = ui.split("@media (max-width: 36rem)")[-1].split("</style>")[0]
    assert "overflow-x: auto" in phone and "td[colspan]" in phone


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
    ui = Path("scripts/ops/desk_ui.html").read_text(encoding="utf-8")
    server = Path("scripts/ops/crypto_desk.py").read_text(encoding="utf-8")
    data = Path("scripts/ops/desk_data.py").read_text(encoding="utf-8")
    # 분모 생산: /api/trade performance.seed + perf_series kpi.seed
    assert '"performance": {' in server and '"seed": seed' in server
    assert '"seed": (account.get("account") or {}).get("seed")' in data
    # 소비: 헬퍼 + 성과 스트립 % 병기 + 운영 탭 오늘 실현 셀
    assert "function fmtQuoteWithPct" in ui
    assert "fmtQuoteWithPct(a.total_realized_net, a.seed)" in ui
    assert "fmtQuoteWithPct(perf.today_realized, perf.seed)" in ui
    assert ui.count("fmtQuoteWithPct(") >= 5  # 정의 1 + 소비 4(누적·오늘·미실현·운영탭)


def test_desk_batch_axis_version_tracks_replay_ssot():
    """desk_data._CURRENT_BATCH_VERSION 은 replay 그래프를 데스크 런타임에 끌어오지 않으려는
    상수 복제 — 드리프트는 이 테스트가 잠근다(SSOT = auto_trade.replay.batch.BATCH_VERSION)."""
    import sys
    sys.path.insert(0, str(Path("00_auto_trade/src").resolve()))
    from auto_trade.replay.batch import BATCH_VERSION

    import desk_data
    assert desk_data._CURRENT_BATCH_VERSION == BATCH_VERSION
