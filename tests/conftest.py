"""공유 픽스처 — 모든 테스트에서 킬스위치 디스크 파일을 격리한다."""
from pathlib import Path

import pytest

import config.settings as settings_module
import engine.risk.risk.kill_switch as ks_module


@pytest.fixture(autouse=True)
def _isolate_kill_switch(monkeypatch, tmp_path):
    """각 테스트마다 kill_switch 디스크 경로를 임시 디렉토리로 교체.

    실운영 data/kill_switch.json 이 활성 상태더라도 테스트에 영향을 주지 않는다.
    """
    kill_file = tmp_path / "kill_switch.json"
    freq_file = tmp_path / "freq_kill_cache.json"

    monkeypatch.setattr(ks_module, "_KILL_PATH", str(kill_file))
    monkeypatch.setattr(ks_module, "_FREQ_PATH", str(freq_file))
    monkeypatch.setattr(ks_module, "_FREQ_LOADED", False)


@pytest.fixture(autouse=True)
def _isolate_maker_order_registry(monkeypatch, tmp_path):
    """R-2: maker_order_registry 싱글톤을 per-test tmp 로 격리 + 리셋.

    pending_resting_margin() 이 executor 사이징 / RiskEngine 안전망에 배선되며 registry
    싱글톤(기본 data/state/maker_entry_orders.json — 실운영 WORKING leg2 포함 가능)을 읽으므로,
    격리 없으면 예산 테스트가 라이브 resting 예약을 흡수해 비결정적으로 깨진다(kill_switch 격리와
    동일 위생). 자체 경로를 setenv 하는 테스트는 test-body monkeypatch 가 override(autouse 뒤 실행).
    """
    from engine.execute.execution.maker_order_registry import (
        reset_maker_working_order_registry_singleton,
    )
    monkeypatch.setenv(
        "CRYPTO_MAKER_ORDER_REGISTRY_PATH", str(tmp_path / "maker_entry_orders.json"))
    reset_maker_working_order_registry_singleton()
    yield
    reset_maker_working_order_registry_singleton()


@pytest.fixture(autouse=True)
def _isolate_live_dd_active_monitor():
    """P3-⑤: live_drawdown_monitor 모듈 registry(_active_monitor) 를 매 테스트 후 리셋.

    한 테스트가 register_active_monitor(mon) 후 리셋을 잊으면 이후 테스트의 executor 사이징
    경로(get_current_dd_pct)가 stale monitor 의 dd 를 읽어 오염된다 — kill_switch 격리와 동일 위생.
    """
    from engine.risk.risk.live_drawdown_monitor import register_active_monitor
    yield
    register_active_monitor(None)


@pytest.fixture(autouse=True)
def _isolate_ev_pwin_source(monkeypatch, tmp_path):
    """EV Stage-2 p_win accessor(engine_health)가 테스트에서 로컬 실 trade_log 를 읽지 않도록 격리.

    _TRADE_LOG → tmp 부재 파일(load_raw_trades=[]) = 데이터 없음 → resolve_entry_p_win 은
    이론 prior(trend 0.40/revert 0.55)로 **결정적**(로컬 실데이터 의존 비결정 테스트 방지 —
    kill_switch 격리와 동일 위생). test_engine_health 는 trades= 명시 주입, test_win_prior 는
    compute_engine_health 스텁이라 무영향."""
    import engine.decide.grade.win_prior as _wp
    import engine.learn.review.engine_health as _eh
    monkeypatch.setattr(_eh, "_TRADE_LOG", tmp_path / "trade_log_isolated.json")
    _wp._PWIN_CACHE.clear()
    yield
    _wp._PWIN_CACHE.clear()


@pytest.fixture(autouse=True)
def _isolate_ai_native_persistent_logs(monkeypatch, tmp_path):
    """IMP-373 (2026-06-06) — 어떤 테스트도 AI Native / review 의 *프로덕션* 영속
    파일을 건드리지 못하게 per-test tmp 로 강제한다.

    실사례(멀티에이전트+Codex 포렌식 확정): test_imp208_orchestrator.py 등이
    `_MockPosition(entry=67500, sl=66800)` 로 실제 orchestrator.evaluate_position() 를
    돌리는데 `CRYPTO_AINC_ACTION_JOURNAL` 격리를 안 해, action_executor.journal_path()
    의 하드코딩 fallback(data/ai_native_actions.jsonl)으로 461 행이 누적 → /ai_status·
    dashboard·daily_review·readiness·attribution 오염(학습루프 인접 S1). response_log.jsonl
    에는 MagicMock join 키까지 누출됨. 본 fixture 가 env(저널)와 모듈 경로(response_log._PATH 등)
    를 전부 tmp 로 돌려 차단한다. 명시적으로 tmp/override 를 넘기는 테스트는 그 값이 우선(무영향).
    """
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "ai_native_actions.jsonl"))
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_JOURNAL", str(tmp_path / "ai_native_entry_params.jsonl"))
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_LINKS_JOURNAL", str(tmp_path / "ai_native_entry_params_links.jsonl"))
    monkeypatch.setenv("CRYPTO_AINC_EVOLUTION_HISTORY", str(tmp_path / "evolution_history.jsonl"))
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_PATH", str(tmp_path / "weapon_weights.json"))

    # 모듈 상수 경로(env 미사용 writer) — 실재 확인된 속성만 패치.
    import engine.learn.review.response_log as _response_log
    import engine.decide.signal.engine_profile as _engine_profile
    import engine.learn.review.self_evolution_scheduler as _evo_scheduler
    import engine.decide.signal.score_funnel as _score_funnel  # S4b funnel 텔레메트리 격리
    import engine.manage.manage.position_monitor as _position_monitor  # L1(2026-07-08) early_loss_cut journal

    monkeypatch.setattr(_response_log, "_PATH", tmp_path / "response_log.jsonl", raising=True)
    monkeypatch.setattr(_engine_profile, "_LOG_PATH", tmp_path / "entry_decisions.jsonl", raising=True)
    monkeypatch.setattr(_evo_scheduler, "_STATE_PATH", tmp_path / "self_evolution_scheduler.json", raising=True)
    monkeypatch.setattr(_score_funnel, "_DEFAULT_FUNNEL_LOG", tmp_path / "funnel_events.jsonl", raising=True)
    # L1 early_loss_cut 관측 journal — 모듈 상수(import-time). 격리 누락 시 pytest 가 실 observe
    # 경로(data/observe/early_loss_cut.jsonl)에 합성행 누적(2026-07-08 실사고 31행 오염 확인).
    monkeypatch.setattr(
        _position_monitor, "_EARLY_LOSS_CUT_JOURNAL",
        tmp_path / "early_loss_cut.jsonl", raising=True)


@pytest.fixture(autouse=True)
def _isolate_ai_native_proposal_staleness_in_tests(monkeypatch):
    """P3 (2026-06-12) env 격리 — `.env` 의 `CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC=45`
    (staleness window widen)이 import bot 의 load_dotenv(override=True) 로 os.environ 에
    누출되면, orchestrator.apply_proposal 의 widen 가드(_proposal_max_age_sec()>15)가
    활성화돼 current_price 미주입 단위테스트가 'no_live_price' 로 stale-drop(return None)
    된다. 실사례: test_imp208_orchestrator.py::test_orchestrator_kill_switch_blocks 가
    bot-import 테스트 뒤에 돌면 evaluate_position 이 kill_switch 단계 도달 전 None 반환 →
    `result.reason` AttributeError(격리 단독 실행 시엔 PASS = 전형적 env-leak flaky).

    코드 default(미설정 → 15 = byte-identical no-op widen) 로 복귀시킨다. widen/stale-price
    재검증 자체 동작은 test_p3_llm_recovery.py 가 monkeypatch.setenv 로 명시 검증(test body
    setenv 가 autouse 뒤에 실행되므로 우선). 다른 ~25개 CRYPTO_* 격리 픽스처와 동일한 hole
    방지 — staleness window family(max_age + price_drift_cap) 둘 다 격리.
    """
    monkeypatch.delenv("CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC", raising=False)
    monkeypatch.delenv("CRYPTO_AINC_PROPOSAL_PRICE_DRIFT_CAP", raising=False)


@pytest.fixture(autouse=True)
def _isolate_phase6_overhaul_flags_in_tests(monkeypatch):
    """Phase 6 overhaul (2026-06-13) env 격리 — `.env` 의 매매 스타일 갈아엎기 플래그(zone-style/
    scenario entry·execute/차트패턴 13/MAX_LOSS_R)가 import bot 의 load_dotenv(override=True) 로
    os.environ 에 누출되면, default-off/parity 를 검증하는 단위테스트(test_scenario_queue/
    test_bot_scenario_pass/test_zone_scenario/test_b1_b2_b3)가 깨진다. 테스트는 *코드 default*
    (legacy·scenario off·차트 off)를 검증해야 하므로 격리. 실제 활성화 동작은 명시 setenv 테스트가 검증."""
    for _k in (
        "CRYPTO_TRADING_STYLE", "CRYPTO_SCENARIO_ENTRY_ENABLED", "CRYPTO_SCENARIO_EXECUTE_ENABLED",
        "CRYPTO_MAX_LOSS_R_CAP",
        "CRYPTO_CHART_DOUBLE_BOTTOM_ENABLED", "CRYPTO_CHART_DOUBLE_TOP_ENABLED",
        "CRYPTO_CHART_HNS_ENABLED", "CRYPTO_CHART_INV_HNS_ENABLED",
        "CRYPTO_CHART_ASC_TRIANGLE_ENABLED", "CRYPTO_CHART_DESC_TRIANGLE_ENABLED",
        "CRYPTO_CHART_SYM_TRIANGLE_ENABLED", "CRYPTO_CHART_RANGE_BREAKOUT_ENABLED",
        "CRYPTO_CHART_BULL_FLAG_ENABLED", "CRYPTO_CHART_BEAR_FLAG_ENABLED",
        "CRYPTO_CHART_RISING_WEDGE_ENABLED", "CRYPTO_CHART_FALLING_WEDGE_ENABLED",
        "CRYPTO_CHART_CUP_HANDLE_ENABLED",
    ):
        monkeypatch.delenv(_k, raising=False)


@pytest.fixture(autouse=True)
def _isolate_ladder_maker_lifecycle_flags_in_tests(monkeypatch):
    """IMP-284 ③-C / P3 (2026-06-29, 2026-07-02 default ON 반영) env 격리 — `.env` 의
    ladder/maker 실주문 배선 플래그(`CRYPTO_PAPER_RESTING_SIM_ENABLED`·
    `CRYPTO_LIMIT_ORDER_ENABLED`·`CRYPTO_LADDER_EXECUTE_ENABLED`·
    `CRYPTO_PENDING_MAKER_LIFECYCLE_ENABLED`)가 import bot 의 load_dotenv(override=True) 로
    os.environ 에 누출되면 코드 default 를 검증하는 단위테스트가 순서-의존 flaky 가 된다.
    delenv 로 **코드 default(2026-07-02 부터 ON)** 에 떨어뜨려 격리한다 — env 값이 아닌
    코드 default 가 테스트 기준. OFF(rollback) 동작 검증은 각 테스트가
    monkeypatch.setenv(k, "0") 로 명시(autouse 뒤 실행이라 우선), ON 활성 동작은
    test_ladder_execute.py `_ladder_exec_env` 등이 setenv "1" 로 명시 검증."""
    for _k in (
        "CRYPTO_PAPER_RESTING_SIM_ENABLED",
        "CRYPTO_LIMIT_ORDER_ENABLED",
        "CRYPTO_LADDER_EXECUTE_ENABLED",
        "CRYPTO_PENDING_MAKER_LIFECYCLE_ENABLED",
    ):
        monkeypatch.delenv(_k, raising=False)


@pytest.fixture(autouse=True)
def _isolate_divergence_baseline(monkeypatch, tmp_path):
    """A5 (2026-06-07) — 괴리 baseline 영속 파일을 per-test tmp 로 격리 + 싱글톤 리셋.

    실운영 data/divergence_baseline.json 누적이 테스트에 누설되지 않게. 명시 path 를
    넘기는 테스트(test_divergence_baseline.py)는 그 값 우선(무영향).
    """
    monkeypatch.setenv("CRYPTO_DIVERGENCE_BASELINE_PATH", str(tmp_path / "divergence_baseline.json"))
    monkeypatch.setenv("CRYPTO_CVD_BASELINE_PATH", str(tmp_path / "cvd_divergence_baseline.json"))
    monkeypatch.setenv("CRYPTO_EDGE_OBSERVE_JOURNAL", str(tmp_path / "edge_observe.jsonl"))
    monkeypatch.setenv("CRYPTO_BTC_OBSERVE_PATH", str(tmp_path / "btc_observe.json"))  # DATA_LAYER §5-D 격리
    import engine.observe.analysis.divergence_baseline as _div_base
    _div_base.reset_default_provider()
    _div_base.reset_cvd_provider()
    import engine.learn.review.a5_positioning_observe as _a5obs
    _a5obs._last_would.clear()        # would-action 전이 dedup 상태 격리
    _a5obs._last_confluence.clear()   # §3 confluence 전이 dedup 격리


@pytest.fixture(autouse=True)
def _no_taker_flow_network(monkeypatch):
    """A2 (2026-06-07) — taker_flow 싱글톤이 테스트 중 실 네트워크(현물/선물 klines) 호출 못하게.

    observe_cvd(local import) 등 싱글톤 사용처에 no-network stub 주입. 엔진 테스트는 명시적으로
    get_default_taker_client 를 mock(우선), test_taker_flow_client 는 직접 인스턴스(무영향)."""
    import engine.observe.scanner.taker_flow_client as _tfc
    _tfc._default_client = None
    _stub = _tfc.TakerFlowClient()
    monkeypatch.setattr(_stub, "_fetch", lambda *a, **k: None)  # 네트워크 차단
    monkeypatch.setattr(_tfc, "get_default_taker_client", lambda: _stub)


@pytest.fixture(autouse=True)
def _disable_position_reconcile_in_tests(monkeypatch):
    """IMP-100 — 테스트 중 reconcile/disk-persist 모두 OFF.

    실 운영에서는 default ON. 테스트는 명시적으로 활성화 (재정의)하여 검증.
    """
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "0")


@pytest.fixture(autouse=True)
def _disable_paper_persist_in_tests(monkeypatch):
    """IMP-353 — 테스트 중 PaperBroker 디스크 영속 OFF (공유 data/positions_paper.json
    의 테스트 간 상태 누설 차단). 실 운영(bot paper 모드)에서는 default ON. paper 영속 자체
    검증은 test_paper_broker.py 가 명시적으로 재활성화(setenv "1" + tmp 경로)한다."""
    monkeypatch.setenv("CRYPTO_PAPER_PERSIST_ENABLED", "0")


@pytest.fixture(autouse=True)
def _isolate_live_positions_path_in_tests(monkeypatch, tmp_path):
    """IMP-353 보강 (2026-06-06) — 어떤 테스트도 라이브 봇 런타임 SSOT 포지션 파일
    (data/positions_paper.json / data/positions_binance_virtual.json)을 절대 로드/저장하지
    못하도록 *기본 경로 자체*를 per-test tmp 로 강제한다.

    근거(실사례): bot.py 가 paper 포지션을 열면 디스크에 영속되는데, 테스트가
    PaperBroker(Settings()) 처럼 기본 경로로 broker 를 만들면 그 라이브 stale 포지션을
    로드 → duplicate_position_guard 오발동 → 비결정적 실패(test_executor_blocks_invalid_stop_loss
    가 3674 passed 직후 라이브 BTCUSDT 진입으로 red 전환된 실사례).

    1차 방어는 `_disable_paper_persist_in_tests`(persist OFF) + `_disable_position_reconcile_in_tests`
    (reconcile OFF)로 디스크 로드 자체를 끄는 것이다. 본 fixture 는 그 둘을 명시적으로 재활성화
    (persist/reconcile ON)하면서 tmp 경로 지정을 빠뜨린 (미래) 테스트까지 라이브 파일을 건드리지
    못하게 막는 **경로 레벨 2차 방어**다. 명시적으로 paper_positions_path 를 넘기는 테스트는
    그 값이 그대로 우선한다(override 무영향).

    구현: Settings 는 frozen dataclass 라 클래스 속성 패치로는 `Settings()` 산출 기본값이
    안 바뀐다(기본값이 생성 시점에 `__init__.__defaults__` 로 baked-in). 그래서 baked-in
    기본값 튜플에서 라이브 SSOT Path 두 개만(파일명 매칭) tmp 로 치환한다 — 위치/순서 보존,
    다른 기본값 무영향. 매매 로직은 무변경(테스트 격리 전용)."""
    redirect = {
        "positions_paper.json": tmp_path / "positions_paper.json",
        "positions_binance_virtual.json": tmp_path / "positions_binance_virtual.json",
    }
    original = settings_module.Settings.__init__.__defaults__ or ()
    patched = tuple(
        redirect[d.name] if isinstance(d, Path) and d.name in redirect else d
        for d in original
    )
    monkeypatch.setattr(settings_module.Settings.__init__, "__defaults__", patched)


@pytest.fixture(autouse=True)
def _disable_ledger_venue_filter_in_tests(monkeypatch):
    """IMP-354 — 테스트 중 venue 필터 OFF (전체 ledger). 실 운영 default ON 이지만 test fixture
    는 log_trade default mode='paper' 인데 active venue 는 'binance_virtual'(미설정)이라, 필터
    ON 이면 fixture trade 가 전량 걸러진다. venue 필터 자체 검증은 전용 테스트가 명시적으로
    재활성화(setenv "1" + CRYPTO_BROKER)한다. (실 운영은 라이브가 settings.mode 로 태깅해 정합.)"""
    monkeypatch.setenv("CRYPTO_LEDGER_VENUE_FILTER_ENABLED", "0")


@pytest.fixture(autouse=True)
def _disable_mfe_path_observer_in_tests(monkeypatch):
    """IMP-356 — 테스트 중 MFE-path observer OFF (실 운영 default ON). OFF 면 trade_logger 가
    MAJOR_ALT 만 volatility_zone 저장하던 기존 동작 보존 + position_monitor hook skip(파일 미생성).
    observer 자체 검증은 전용 테스트가 명시적으로 재활성화(setenv "1")한다."""
    monkeypatch.setenv("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "0")


@pytest.fixture(autouse=True)
def _isolate_trading_mode_in_tests(monkeypatch):
    """Phase 6 — trading_mode profile env 주입이 테스트 간 누설되지 않도록 격리.

    apply_mode() 가 os.environ 에 변수를 inject 하므로, 다른 테스트가 추후
    `if os.getenv("CRYPTO_VOLUME_GATE_MODE")` 같은 분기에서 오염된 값을 보게 됨.
    각 테스트는 default OFF 상태에서 시작 — 페르소나/추매/percentile 등 명시 검증
    테스트만 setenv 로 재활성.
    """
    monkeypatch.setenv("CRYPTO_TRADING_MODE", "")
    monkeypatch.delenv("CRYPTO_PERSONA_ROUTER_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_ADDON_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_ADOPTION_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_ADOPTION_APPLY", raising=False)
    monkeypatch.delenv("CRYPTO_ADOPTION_CONFIRM", raising=False)
    monkeypatch.delenv("CRYPTO_VOLUME_GATE_MODE", raising=False)
    monkeypatch.delenv("CRYPTO_VOLUME_GATE_PERCENTILE", raising=False)


@pytest.fixture(autouse=True)
def _disable_llm_in_tests(monkeypatch):
    """테스트 중 LLM 호출 전부 비활성화 — Ollama 실행 여부와 무관하게 결정론적 동작 보장.

    env var 만 설정한다. position_monitor._llm_exit_should_defer 는 os.environ 을
    동적으로 읽으므로 env var 설정으로 충분 (모듈 수준 캐시 패치 불필요).
    LLM 동작 자체를 테스트하는 파일(test_llm_exit_sanity_integration.py 등)은
    자체적으로 monkeypatch.setenv("CRYPTO_LLM_EXIT_SANITY_ENABLED", "1") 로 재활성.
    """
    monkeypatch.setenv("CRYPTO_LLM_ENTRY_PC_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_LLM_EXIT_SANITY_ENABLED", "0")


@pytest.fixture(autouse=True)
def _disable_grade_sizing_in_tests(monkeypatch):
    """Grade sizing 기본 OFF — import bot의 load_dotenv(override=True) env 오염 방어.

    CRYPTO_GRADE_SIZING_ENABLED=1 이 os.environ 에 주입되면 A+ 등급 ×1.2 사이징이
    활성화되어 notional=3600 > concentration_cap=3000 으로 blocked 반환.
    executor/llm_executor 테스트 기본값을 보호. grade_sizing 자체 테스트는
    monkeypatch.setenv("CRYPTO_GRADE_SIZING_ENABLED", "1") 으로 재활성.
    """
    monkeypatch.setenv("CRYPTO_GRADE_SIZING_ENABLED", "0")


@pytest.fixture(autouse=True)
def _disable_dynamic_slippage_in_tests(monkeypatch):
    """Dynamic slippage 기본 OFF — IMP-119 회귀 fix (2026-05-26).

    `.env` 의 `CRYPTO_DYNAMIC_SLIPPAGE_ENABLED=1` 가 settings load 경유로
    os.environ 에 누적되면 ``compute_slippage_bps`` 가 tier × session multiplier
    를 적용해서 base 1bps → 7bps 같은 변형이 발생. entry_distance_floor 처럼
    base slippage 를 곧이곧대로 기대하는 테스트가 비결정적으로 fail. dynamic
    slippage 자체 테스트는 monkeypatch.setenv 로 재활성.
    """
    monkeypatch.setenv("CRYPTO_DYNAMIC_SLIPPAGE_ENABLED", "0")


@pytest.fixture(autouse=True)
def _disable_be_fee_aware_in_tests(monkeypatch):
    """IMP-BE-AWARE/IMP-121/IMP-123 운영 활성 env 격리 (2026-05-26).

    `.env` 의 신규 토글 (`CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED=1`,
    `CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED=1`, `CRYPTO_PERSONA_MTF_BLEND_ENABLED=1`
    등) 이 settings load 경유로 os.environ 에 leak 되면 기존 IMP-061 BE-R
    테스트(정확 entry 기대)와 chandelier/persona 단위테스트가 비결정적 fail.
    각 IMP 자체 테스트는 monkeypatch.setenv 로 재활성.
    """
    for key in (
        "CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED",
        "CRYPTO_BREAKEVEN_BUFFER_R",
        "CRYPTO_BREAKEVEN_FEE_BUFFER_MULT",
        "CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED",
        "CRYPTO_TRAIL_TIGHT_MIN",
        "CRYPTO_TRAIL_TIGHT_MAX",
        "CRYPTO_TRAIL_LOOSE_MIN",
        "CRYPTO_TRAIL_LOOSE_MAX",
        "CRYPTO_TRAIL_MULT_MIN",
        "CRYPTO_TRAIL_MULT_MAX",
        "CRYPTO_PERSONA_MTF_BLEND_ENABLED",
        "CRYPTO_PERSONA_MTF_BLEND_FACTOR",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _disable_promotion_trend_gate_in_tests(monkeypatch):
    """IMP-227 (2026-05-30) env 격리 — `.env` 의 `CRYPTO_PROMOTION_REQUIRE_TREND_FLIP=1`
    이 import bot 의 load_dotenv(override=True) 로 os.environ 에 누출되면, profit-only
    승격을 기대하는 기존 test_style_manager 가 추세게이트 ON 상태로 fail. 추세게이트
    자체 동작은 test_promotion_trend_gate.py 가 monkeypatch.setenv 로 명시 검증한다.
    """
    monkeypatch.delenv("CRYPTO_PROMOTION_REQUIRE_TREND_FLIP", raising=False)


@pytest.fixture(autouse=True)
def _disable_scalp_promotion_guard_in_tests(monkeypatch):
    """IMP-366 env 격리 — `.env` 의 `CRYPTO_SCALP_PROMOTION_GUARD_MODE=enforce` 가
    import bot 의 load_dotenv(override=True) 로 os.environ 에 누출되면, legacy widen
    승격(promote_to_swing)을 기대하는 test_style_manager 가 enforce(스캘프 TP1 보존)
    경로로 fail. enforce/observe/off 자체 동작은 test_style_manager 가 monkeypatch.setenv
    로 명시 검증한다(코드 default=observe 로 복귀).
    """
    monkeypatch.delenv("CRYPTO_SCALP_PROMOTION_GUARD_MODE", raising=False)


@pytest.fixture(autouse=True)
def _disable_new_edge_engines_in_tests(monkeypatch):
    """AB-0023/0029 env 격리 — `.env` 활성화 정책(독립·검증분=ON)으로 신규 optional
    엔진 플래그(`CRYPTO_VWAP_BAND_REVERSION_ENABLED=1`, `CRYPTO_NAKED_POC_ENABLED=1` 등)가
    import bot 의 load_dotenv(override=True) 로 os.environ 에 누출되면, 각 엔진의
    `test_disabled_by_default` 와 entry plugin default-on 격리 테스트가
    (test_b1_b2_b3) 가 fail. 코드 default(OFF) 로 복귀시킨다. 각 엔진 발화 테스트는
    is_enabled() 비의존(evaluate 직접 호출)이라 영향 없음.
    ⚠️ 신규 entry plugin(taxonomy `_CRYPTO_ENTRY_PLUGIN_FLAGS`) 추가 시 본 목록도 갱신.
    """
    for key in (
        "CRYPTO_SUPPORT_DIP_LONG_ENABLED",
        "CRYPTO_VWAP_BAND_REVERSION_ENABLED",
        "CRYPTO_NAKED_POC_ENABLED",
        "CRYPTO_BASIS_EXTREME_FADE_ENABLED",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _disable_rvol_tod_in_tests(monkeypatch):
    """AB-0027 D3 env 격리 — `.env` 의 `CRYPTO_RVOL_TOD_ENABLED=1`(observe 활성화)가
    import bot 의 load_dotenv(override=True) 로 os.environ 에 누출되면, 브레이크아웃 엔진
    테스트(Donchian/SessionRange/VolContraction)가 rvol_tod_provider 를 활성화해 **실
    네트워크 fetch**(get_klines_range) 를 타 느려지고/flaky. 코드 default(OFF) 로 복귀.
    rvol_tod 자체 테스트는 monkeypatch.setenv + stub client 로 명시 검증한다.
    """
    for key in ("CRYPTO_RVOL_TOD_ENABLED", "CRYPTO_RVOL_TOD_ENFORCE"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _disable_session_dynamic_in_tests(monkeypatch):
    """D4 env 격리 — `.env` 의 `CRYPTO_SESSION_DYNAMIC_ENABLED=1`(observe 활성화)가
    import bot 의 load_dotenv(override=True) 로 os.environ 에 누출되면, get_session_context
    가 동적 레이어를 타 내부 macro_regime 조회(provider 호출) + observe 로깅이 발생하고,
    정적 세션 동작을 기대하는 test_analysis 세션 테스트가 흔들린다. 코드 default(정적) 로 복귀.
    D4 자체 테스트는 monkeypatch.setenv + regime override 로 명시 검증한다.
    """
    for key in ("CRYPTO_SESSION_DYNAMIC_ENABLED", "CRYPTO_SESSION_DYNAMIC_ENFORCE",
                "CRYPTO_SESSION_DYNAMIC_UPGRADE_ENABLED", "CRYPTO_SESSION_EVENT_RESOLVE_ENABLED",
                "CRYPTO_SESSION_RVOL_LOW", "CRYPTO_SESSION_RVOL_HIGH"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _disable_vol_target_sizing_in_tests(monkeypatch):
    """D5 env 격리 — R9(2026-06-23) observe 제거 후 default=ON(live downside-only). live default 가
    executor combined_mult 사이징 테스트(vol_state 미설정 snapshot 이라도)에 끼어들지 않도록 명시 OFF.
    D5 자체 테스트는 monkeypatch.setenv("...ENABLED","1") 로 live 검증한다.
    """
    monkeypatch.setenv("CRYPTO_VOL_TARGET_SIZING_ENABLED", "0")
    monkeypatch.delenv("CRYPTO_VOL_TARGET_SIZE_UP_ENABLED", raising=False)
    for st in ("CALM", "NORMAL", "ELEVATED", "PANIC", "UNKNOWN"):
        monkeypatch.delenv(f"CRYPTO_VOL_TARGET_FACTOR_{st}", raising=False)


@pytest.fixture(autouse=True)
def _disable_vol_of_vol_freeze_in_tests(monkeypatch):
    """AB-0028 격리 — R9(2026-06-23) observe 제거 후 default=ON(live entry freeze). live default 가
    executor 진입경로 통합테스트(vov_high snapshot + breakout 엔진)에 끼어들어 차단하지 않도록 명시 OFF.
    게이트 자체 테스트는 monkeypatch.setenv("...ENABLED","1") 로 live 검증한다.
    """
    monkeypatch.setenv("CRYPTO_VOL_OF_VOL_FREEZE_ENABLED", "0")
    # Codex S3: ENGINES override 가 외부 env 에 있으면 기본 freeze set 을 대체 → gate 테스트 오염. 격리.
    monkeypatch.delenv("CRYPTO_VOL_OF_VOL_FREEZE_ENGINES", raising=False)


@pytest.fixture(autouse=True)
def _disable_regime_engine_gate_in_tests(monkeypatch):
    """AB-0031 격리 — R9(2026-06-23) observe 제거 후 default=ON(live 억제). live default 가
    executor 진입경로 통합테스트(trend엔진+range / MR엔진+trend snapshot)를 차단하지 않도록 명시 OFF.
    게이트 자체 테스트는 monkeypatch.setenv("...ENABLED","1") 로 live 검증한다.
    """
    monkeypatch.setenv("CRYPTO_REGIME_ENGINE_GATE_ENABLED", "0")
    monkeypatch.delenv("CRYPTO_REGIME_GATE_ADX_TREND", raising=False)
    monkeypatch.delenv("CRYPTO_REGIME_GATE_ADX_RANGE", raising=False)


@pytest.fixture(autouse=True)
def _disable_tp_downward_in_tests(monkeypatch):
    """tp_downward 격리 — R9(2026-06-23) observe 제거 후 default=ON(live TP 하향). live default 가
    position_monitor 통합테스트(EXHAUSTION + 이익확보 포지션)의 TP 를 실제로 내리지 않도록 명시 OFF.
    pure function(evaluate_tp_downward)은 mode-무관이라 자체 테스트(test_tp_downward.py)는 영향 없음.
    """
    monkeypatch.setenv("CRYPTO_TP_DOWNWARD_ENABLED", "0")


@pytest.fixture(autouse=True)
def _disable_pre_tp_trail_defer_in_tests(monkeypatch):
    """pre_tp_trail_defer 격리 — R9(2026-06-23) observe 제거 후 default=ON(live). live default 가
    position_monitor 통합테스트의 pre_tp_profit_trail tighten 을 RUNNER 조건에서 skip 하지 않도록 명시 OFF.
    pure function(evaluate_trail_defer)은 is_enabled-무관이라 자체 테스트(test_pre_tp_trail_defer.py)는 영향 없음.
    """
    monkeypatch.setenv("CRYPTO_PRE_TP_TRAIL_DEFER_ENABLED", "0")


@pytest.fixture(autouse=True)
def _disable_low_vol_entry_gate_in_tests(monkeypatch):
    """IMP-357 격리 — R9(2026-06-23) observe 제거 후 default=ON(live block/size_down). live default 가
    executor 진입경로 통합테스트(quiet zone + cost_r≥임계)를 차단하지 않도록 명시 OFF.
    pure function(evaluate_entry_sufficiency)은 is_enabled-무관이라 자체 테스트는 영향 없음.
    게이트 자체 통합테스트(test_imp357)는 모듈 _isolate_gates 가 ENABLED=1 로 재설정(conftest 後 실행)."""
    monkeypatch.setenv("CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED", "0")


@pytest.fixture(autouse=True)
def _disable_btc_fast_sl_in_tests(monkeypatch):
    """btc_fast_sl 격리 — dormant 통합 D-3c(2026-06-23) default ON(fast profit-lock) 전환 후,
    position_monitor 통합테스트의 BTC 포지션 SL 을 fast_profit_r 로 tighten 하지 않도록 명시 OFF.
    btc_fast_sl 자체 테스트(test_btc_fast_sl)는 setenv("...ENABLED","1")/delenv 로 명시 검증한다.
    """
    monkeypatch.setenv("CRYPTO_BTC_FAST_SL_ENABLED", "0")


@pytest.fixture(autouse=True)
def _disable_slippage_walk_in_tests(monkeypatch):
    """slippage_walk 격리 — dormant 통합 D-3b(2026-06-23) default ON(qty cap) 전환 후, executor
    sizing 통합테스트의 qty 가 orderbook depth cap 으로 축소되지 않도록 명시 OFF. walk 함수 자체
    테스트(test_imp_c1)는 setenv("...ENABLED","1") 로 명시 검증한다."""
    monkeypatch.setenv("CRYPTO_SLIPPAGE_WALK_ENABLED", "0")


@pytest.fixture(autouse=True)
def _disable_exit_vol_chandelier_in_tests(monkeypatch):
    """D6 env 격리 — R9(2026-06-23) mode 토글 폐기 후 on/off default OFF. `.env` 누출로 D6 적응이
    켜지면 chandelier/partial/maxhold 테스트의 SL/exit 산출이 흔들리므로 코드 default(OFF=적응 미적용)
    로 복귀. D6 자체 테스트는 monkeypatch.setenv("...ENABLED","1") 로 명시 검증한다.
    """
    monkeypatch.delenv("CRYPTO_EXIT_VOL_CHANDELIER_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_EXIT_VOL_MAXHOLD_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_EXIT_VOL_MAXHOLD_LENGTHEN_ENABLED", raising=False)


@pytest.fixture(autouse=True)
def _disable_d8_regime_limits_in_tests(monkeypatch):
    """D8 env 격리 — `.env` 의 `CRYPTO_D8_DYNAMIC_LIMITS_ENABLED=1`(활성화)가 import bot 의
    load_dotenv(override=True) 로 os.environ 에 누출되면, risk_engine 한도 테스트(concurrent/
    single_symbol)가 regime 타이트닝을 타 비결정적. 코드 default(off=static) 로 복귀.
    D8 자체 테스트는 monkeypatch.setenv 로 명시 검증한다.
    """
    monkeypatch.delenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", raising=False)
    monkeypatch.delenv("CRYPTO_D8_ALLOW_LOOSEN", raising=False)


@pytest.fixture(autouse=True)
def _disable_mtf_swing_ab_in_tests(monkeypatch):
    """IMP-273/274/275 (2026-05-31) env 격리 — 매매0건 대응 A+B 활성 플래그가
    `.env` 의 load_dotenv(override=True) 로 os.environ 에 누출되면, persona 강등을
    기대하는 기존 persona 테스트 / 옵션엔진 개수 테스트(test_b1_b2_b3) /
    `test_disabled_by_default` 가 비결정적 fail. 각 IMP 자체 테스트는 monkeypatch.setenv
    로 명시 재활성한다.
    """
    for key in (
        "CRYPTO_PERSONA_PRESERVE_SWING_ENABLED",
        "CRYPTO_PERSONA_PRESERVE_MIN_SCORE",
        "CRYPTO_RS_ENABLED",
        "CRYPTO_RS_LOOKBACK_BARS",
        "CRYPTO_RS_TF",
        "CRYPTO_MTF_SWING_ENABLED",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _disable_pre_tp_trail_in_tests(monkeypatch):
    """IMP env 격리 — pre_tp_profit_trail(default ON)이 position_monitor 단위테스트의
    SL 가정을 바꾸므로 isolation 테스트에선 OFF. 자체 동작은 test_pre_tp_profit_trail.py 검증."""
    monkeypatch.setenv("CRYPTO_PRE_TP_PROFIT_TRAIL_ENABLED", "0")


@pytest.fixture(autouse=True)
def _disable_structural_stop_in_tests(monkeypatch):
    """IMP-284 MVP① env 격리 — structural_stop(default ON)이 executor/fee_edge/stop_floor
    단위테스트의 SL/qty/RR 가정을 바꾸므로, isolation 테스트에선 OFF. 구조SL 자체 동작은
    test_structural_stop.py 가 monkeypatch.setenv 로 명시 ON 검증한다.
    """
    monkeypatch.setenv("CRYPTO_STRUCTURAL_STOP_ENABLED", "0")


@pytest.fixture(autouse=True)
def _disable_early_sl_guard_in_tests(monkeypatch):
    """IMP-286 env 격리 — early-SL-guard(default ON)가 btc_fast_sl/action_executor/
    position_monitor 의 '갓 진입 + tighten' 로직 단위테스트를 차단(가드 정상작동)하므로,
    그 isolation 테스트에선 가드 OFF 로 기존 로직만 검증한다. 가드 자체 동작은
    test_stop_tighten_guard.py 가 monkeypatch.setenv 로 명시 ON 검증한다.
    """
    monkeypatch.setenv("CRYPTO_EARLY_SL_GUARD_ENABLED", "0")


@pytest.fixture(autouse=True)
def _force_legacy_gate_mode_in_tests(monkeypatch):
    """IMP-282 (P5) env 격리 — `.env` 의 `CRYPTO_GATE_MODE=data_gen` 이 import bot 의
    load_dotenv(override=True) 로 os.environ 에 누출되면, legacy(기존 차단)를 기대하는
    기존 fee_edge/seq/alt_gate executor 테스트(예: test_executor_blocks_when_gate_on)가
    execute 전환으로 fail. data_gen 자체 동작은 test_gate_policy.py 가 monkeypatch.setenv
    로 명시 검증한다. 경계 override env 도 함께 격리.
    """
    for key in (
        "CRYPTO_GATE_MODE",
        "CRYPTO_GATE_FEE_EXEC_CEILING",
        "CRYPTO_GATE_FEE_DROP_FLOOR",
        "CRYPTO_GATE_SEQ_EXEC_RR",
        "CRYPTO_GATE_SEQ_DROP_RR",
        "CRYPTO_GATE_SEQ_EXEC_SIZE_MULT",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _isolate_combined_mult_clamp_in_tests(monkeypatch):
    """IMP-378 env 격리 — `CRYPTO_COMBINED_MULT_CAP` / `CRYPTO_COMBINED_MULT_FLOOR` 가
    운영 `.env`(import bot 의 load_dotenv(override=True)) 또는 다른 경로로 os.environ 에
    누출되면, `engine.execute.execution.executor._resolve_combined_mult_clamp()` 가 combined_mult
    에 ceiling/floor 를 적용 → executor 사이징 테스트(byte-identical no-op 가정)와 다른
    엔진 사이징 단위테스트가 비결정적으로 흔들린다. 이 두 변수는 production 튜너블
    (CLAUDE.md §4)이므로 다른 ~20개 CRYPTO_* 격리 픽스처와 동일한 hole 방지 대상이다.
    각 테스트는 code default(둘 다 미설정 → no-op)에서 시작 — clamp 자체 동작은
    test_imp378_combined_mult_clamp.py 가 monkeypatch.setenv 로 명시 재활성한다.
    """
    monkeypatch.delenv("CRYPTO_COMBINED_MULT_CAP", raising=False)
    monkeypatch.delenv("CRYPTO_COMBINED_MULT_FLOOR", raising=False)


@pytest.fixture(autouse=True)
def _disable_optional_signal_engines_in_tests(monkeypatch):
    """주인님 OFF금지 정책(2026-06-07): optional 시그널 엔진 9종이 **prod default ON**으로
    전환됨(paper 데이터 수집). 테스트는 결정성 위해 OFF 격리(기존 mfe/structural 패턴 동일).
    각 엔진 자체 검증 테스트는 monkeypatch.setenv(flag,"1") 로 재활성한다."""
    for flag in (
        "CRYPTO_SUPPORT_DIP_LONG_ENABLED", "CRYPTO_VWAP_BAND_REVERSION_ENABLED",
        "CRYPTO_NAKED_POC_ENABLED", "CRYPTO_BASIS_EXTREME_FADE_ENABLED",
        "CRYPTO_CROWD_FADE_ENABLED", "CRYPTO_CROWDED_SQUEEZE_ENABLED",
        "CRYPTO_DONCHIAN_VOLUME_ENABLED", "CRYPTO_KELTNER_RSI_ENABLED",
        "CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED", "CRYPTO_ALMA_STOCH_ENABLED", "CRYPTO_LIQUIDITY_GAP_ENABLED",
        "CRYPTO_MAX_PAIN_PIN_ENABLED", "CRYPTO_SPOT_PERP_CVD_ENABLED",
    ):
        monkeypatch.setenv(flag, "0")


@pytest.fixture(autouse=True)
def _isolate_gemini_api_keys_in_tests(monkeypatch):
    """다중키 Gemini(2026-06-07) env 격리 — 운영 `.env` 의 `GEMINI_API_KEY[_2.._5]` /
    `GOOGLE_API_KEY` 가 import bot 의 load_dotenv(override=True) 로 os.environ 에 누출되면,
    `_gemini_api_keys()` 키 풀이 비어있다고 가정하는 no-key 테스트(예:
    test_gemini_call_without_key_fails_closed / _resolve_provider_gemini_no_key_falls_back_ollama /
    generate_json_keeps_ollama_as_default)가 키 존재 탓에 fail-closed/ollama-fallback 분기를
    못 타고 fail 한다. 키 풀 SSOT(`_GEMINI_KEY_ENV_NAMES`) 전체를 비워 모든 테스트가 no-key 에서
    시작 — 키가 필요한 테스트는 monkeypatch.setenv 로 명시 설정(rotation/env_helpers 가 그렇게 함).
    """
    from engine.learn.ai_native import llm_client as _lc
    for name in _lc._GEMINI_KEY_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
