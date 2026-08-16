"""관제 데스크(:9103) 계약 잠금 — safety REFUTE(2026-08-01) S2 #2 봉합.

이 저장소에서 runtime 기동/정지와 kill 래치 trip/clear에 닿는 유일한 네트워크 리스너의
안전 계약 4종을 잠근다. 어떤 테스트도 실제 ``./ctl``·kill CLI를 실행하지 않는다 —
전부 거부 경로(403/400) 또는 read-only 정적 검사만 친다.
"""
from __future__ import annotations

import inspect
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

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


def test_desk_bundle_generation_rejects_a_construction_bound_override(
    tmp_path, monkeypatch
):
    """생성자로 굳은 다이얼도 여기서 죽는다 — 데스크와 조립이 같은 술어를 쓴다(이원화 금지).

    메뉴 자체가 그 키를 제시하지 않으므로 정상 경로에선 나오지 않지만, LLM 이 지어내면
    '저장은 됐는데 실행이 거절하는 번들'이 남는다.
    """
    document = {
        "bundle_id": "l1-slower-trigger",
        "strategy_id": "L1_fvg_reclaim_day",
        "notes": "트리거 대기를 늘린 변주",
        "parameter_overrides": {"fvg_entry_trigger_wait_seconds": 1800},
        "playbook": {"playbook_id": "none", "steps": []},
    }
    desk_data = _bundle_generator(tmp_path, monkeypatch, document)

    result = desk_data.generate_bundle_from_draft(9, "L1 대기 연장")

    assert "ok" not in result
    assert "construction-bound" in result["error"]
    assert not (tmp_path / "bundles").exists()
    # 메뉴(프롬프트 재료)는 애초에 그 키를 오버라이드 가능 다이얼로 제시하지 않는다.
    specs = desk_data._arsenal_specs()
    assert "fvg_entry_trigger_wait_seconds" not in specs["L1_fvg_reclaim_day"]["parameters"]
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
    assert "stop_dash" in calls, "앱 표면(대시보드)은 정리되어야 한다"


def test_teardown_stops_the_bot_when_autotrade_is_off(toggle, monkeypatch):
    """OFF 면 앱 종료가 전부 정리한다 — 포지션이 남아 있어도 대표님 의사가 우선이다."""
    desk.set_autotrade(False)
    calls = _stub_ctl(monkeypatch, open_positions=3)

    desk._teardown(owner_token=None)

    assert "stop_bot" in calls, "자동매매 OFF 인데 teardown 이 봇을 남겼다"


def _stub_ctl(monkeypatch, *, open_positions):
    """crypto_ctl 의 부작용을 전부 가로채고 호출 이름만 수집한다(실제 프로세스 조작 0)."""
    import crypto_ctl

    calls: list[str] = []

    def _record(name, result=0):
        def _fn(*_args, **_kwargs):
            calls.append(name)
            return result
        return _fn

    monkeypatch.setattr(crypto_ctl, "stop_bot", _record("stop_bot"))
    monkeypatch.setattr(crypto_ctl, "stop_dash", _record("stop_dash"))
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
