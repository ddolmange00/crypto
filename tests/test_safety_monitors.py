"""Step 16 안전망 모니터 (stablecoin / exchange incident) 단위 테스트.

KillSwitch 자동 트리거 검증.
conftest.py의 _isolate_kill_switch fixture가 자동 적용되어
디스크 격리된 임시 파일에 KillSwitch state 저장.
"""

from __future__ import annotations

from typing import Optional

from engine.risk.risk.kill_switch import is_kill_active, get_kill_info, reset_kill
from engine.observe.scanner.exchange_incident_monitor import (
    ExchangeIncidentMonitor,
    HealthSample,
    _ping_url,
)
from engine.observe.scanner.stablecoin_monitor import StablecoinMonitor


# ── Stablecoin Monitor ────────────────────────────────────────────────────

def _make_fetcher(prices: dict):
    """CoinGecko 응답 형식: {cg_id: {"usd": price}}"""
    payload = {cg_id: {"usd": price} for cg_id, price in prices.items()}
    return lambda: payload


def test_stablecoin_normal_pegs_no_trigger():
    """모든 stablecoin이 1.0 부근 → severity=ok, KillSwitch 미발동."""
    fetcher = _make_fetcher({
        "tether": 1.001, "usd-coin": 0.999, "dai": 1.0005, "first-digital-usd": 1.002,
    })
    monitor = StablecoinMonitor(fetcher=fetcher)
    report = monitor.auto_trigger()
    assert report is not None
    assert report.severity == "ok"
    assert is_kill_active() is False


def test_stablecoin_warn_depeg_triggers_entry_only():
    """USDT 1.5% depeg → entry_only 모드."""
    fetcher = _make_fetcher({
        "tether": 0.985, "usd-coin": 1.0, "dai": 1.0, "first-digital-usd": 1.0,
    })
    monitor = StablecoinMonitor(fetcher=fetcher)
    report = monitor.auto_trigger()
    assert report is not None
    assert report.severity == "warn"
    assert report.max_depeg_symbol == "USDT"
    assert is_kill_active() is True
    info = get_kill_info()
    assert info["mode"] == "entry_only"
    assert "stablecoin_depeg" in info["reason"]


def test_stablecoin_critical_depeg_triggers_all_block():
    """USDC 3% depeg → all_block 모드."""
    fetcher = _make_fetcher({
        "tether": 1.0, "usd-coin": 0.97, "dai": 1.0, "first-digital-usd": 1.0,
    })
    monitor = StablecoinMonitor(fetcher=fetcher)
    report = monitor.auto_trigger()
    assert report.severity == "critical"
    assert report.max_depeg_symbol == "USDC"
    info = get_kill_info()
    assert info["mode"] == "all_block"


def test_stablecoin_fetch_failure_returns_none():
    """API 실패 → report None, KillSwitch 미변경."""
    monitor = StablecoinMonitor(fetcher=lambda: None)
    report = monitor.auto_trigger()
    assert report is None
    assert is_kill_active() is False


def test_stablecoin_negative_depeg_above_dollar_also_triggered():
    """1.0보다 높은 가격(차익 패닉)도 abs depeg로 측정."""
    fetcher = _make_fetcher({
        "tether": 1.025, "usd-coin": 1.0, "dai": 1.0, "first-digital-usd": 1.0,
    })
    monitor = StablecoinMonitor(fetcher=fetcher)
    report = monitor.auto_trigger()
    assert report.severity == "critical"   # 2.5% ≥ 2.0
    assert report.max_depeg_symbol == "USDT"


# ── Exchange Incident Monitor ─────────────────────────────────────────────

def _const_pinger(success: bool, latency_ms: Optional[float]):
    return lambda: HealthSample(timestamp=0.0, latency_ms=latency_ms, success=success)


def _timed_fail_pinger(interval_sec: float):
    """호출마다 실패 샘플을 interval 간격 증가 timestamp 로 반환(지속시간 주입, F7 테스트용)."""
    state = {"t": 0.0}

    def _ping():
        ts = state["t"]
        state["t"] += interval_sec
        return HealthSample(timestamp=ts, latency_ms=None, success=False)

    return _ping


def test_exchange_normal_health_no_trigger():
    """정상 latency 100ms → ok."""
    monitor = ExchangeIncidentMonitor(pinger=_const_pinger(True, 100.0))
    for _ in range(5):
        monitor.sample_health()
    report = monitor.check_health()
    assert report.severity == "ok"


# ── F7: 네트워크 kill 과민 완화 (COUNT + MIN_SEC AND 조건) ──────────────────

def test_exchange_4_consecutive_below_count_no_trip(monkeypatch):
    """(i) 4연속(<COUNT 기본5) → 미트립. 지속시간 충분해도 카운트 미달이면 트립 없음."""
    monkeypatch.delenv("CRYPTO_INCIDENT_PING_FAIL_COUNT", raising=False)  # default 5
    monkeypatch.delenv("CRYPTO_INCIDENT_PING_FAIL_MIN_SEC", raising=False)  # default 120
    monitor = ExchangeIncidentMonitor(pinger=_timed_fail_pinger(60.0), history_size=5)
    for _ in range(4):  # timestamps 0,60,120,180 → 지속 180s(>120)나 4<5
        monitor.auto_trigger()
    report = monitor.check_health()
    assert report.consecutive_fails == 4
    assert report.severity == "ok"
    assert is_kill_active() is False


def test_exchange_5_consecutive_and_duration_trips(monkeypatch):
    """(ii) 5연속 + 120s 경과 → 트립 (COUNT=CRIT=5 기본 → all_block). reason 에 카운트·지속초."""
    monkeypatch.delenv("CRYPTO_INCIDENT_PING_FAIL_COUNT", raising=False)
    monkeypatch.delenv("CRYPTO_INCIDENT_PING_FAIL_MIN_SEC", raising=False)
    monitor = ExchangeIncidentMonitor(pinger=_timed_fail_pinger(30.0), history_size=5)
    for _ in range(5):  # timestamps 0,30,60,90,120 → 지속 120s
        monitor.auto_trigger()
    report = monitor.check_health()
    assert report.consecutive_fails == 5
    assert report.severity in ("warn", "critical")
    assert is_kill_active() is True
    info = get_kill_info()
    assert "consecutive_fails_5" in info["reason"]  # 진단성: 연속 카운트
    assert "dur_120s" in info["reason"]              # 진단성: 지속초


def test_exchange_5_consecutive_but_short_duration_no_trip(monkeypatch):
    """(iii) 5연속이나 지속<120s → 미트립 (지속시간 AND 조건 미충족)."""
    monkeypatch.delenv("CRYPTO_INCIDENT_PING_FAIL_COUNT", raising=False)
    monkeypatch.delenv("CRYPTO_INCIDENT_PING_FAIL_MIN_SEC", raising=False)
    monitor = ExchangeIncidentMonitor(pinger=_timed_fail_pinger(20.0), history_size=5)
    for _ in range(5):  # timestamps 0,20,40,60,80 → 지속 80s(<120)
        monitor.auto_trigger()
    report = monitor.check_health()
    assert report.consecutive_fails == 5
    assert report.severity == "ok"
    assert is_kill_active() is False


def test_exchange_legacy_count3_minsec0_immediate_entry_only(monkeypatch):
    """(iv) env COUNT=3 / MIN_SEC=0 → 구 거동 복원(3연속 즉시 entry_only)."""
    monkeypatch.setenv("CRYPTO_INCIDENT_PING_FAIL_COUNT", "3")
    monkeypatch.setenv("CRYPTO_INCIDENT_PING_FAIL_MIN_SEC", "0")
    monitor = ExchangeIncidentMonitor(pinger=_const_pinger(False, None))  # timestamp=0.0
    monitor.auto_trigger()  # 1회
    monitor.auto_trigger()  # 2회
    monitor.auto_trigger()  # 3회 → 즉시 트립
    info = get_kill_info()
    assert is_kill_active() is True
    assert info["mode"] == "entry_only"
    assert "consecutive_fails" in info["reason"]


def test_exchange_legacy_5_consecutive_critical(monkeypatch):
    """구 거동(COUNT=3/MIN_SEC=0)에서 5연속 → critical(all_block)."""
    monkeypatch.setenv("CRYPTO_INCIDENT_PING_FAIL_COUNT", "3")
    monkeypatch.setenv("CRYPTO_INCIDENT_PING_FAIL_MIN_SEC", "0")
    monitor = ExchangeIncidentMonitor(pinger=_const_pinger(False, None))
    for _ in range(5):
        monitor.auto_trigger()
    info = get_kill_info()
    assert info["mode"] == "all_block"


def test_exchange_high_latency_warn():
    """평균 latency 2.5초 → warn."""
    monitor = ExchangeIncidentMonitor(pinger=_const_pinger(True, 2500.0))
    for _ in range(3):
        monitor.sample_health()
    report = monitor.check_health()
    assert report.severity == "warn"


# ── venue-aligned health ping (ENTRY_GATE 진단 정정1 — 며칠 0-fill 직접원인 fix) ──

def test_ping_url_binance_virtual_targets_testnet(monkeypatch):
    """binance_virtual(기본 운영) 모드 → 헬스 ping 이 testnet(거래 venue)을 향한다.

    mainnet-only ping 이 학교/제한망에서 testnet 거래 가능해도 false 트립시키던 버그 fix.
    """
    from config.settings import BINANCE_VIRTUAL_BASE_URL
    monkeypatch.delenv("CRYPTO_INCIDENT_PING_URL", raising=False)
    monkeypatch.setenv("BOT_MODE", "binance_virtual")
    url = _ping_url()
    assert url.startswith(BINANCE_VIRTUAL_BASE_URL)
    assert url.endswith("/fapi/v1/ping")
    assert "demo-fapi" in url  # testnet, mainnet 아님


def test_ping_url_default_mode_is_testnet(monkeypatch):
    """BOT_MODE 미설정 → load_settings 동일 SSOT 로 binance_virtual(testnet) 기본."""
    monkeypatch.delenv("CRYPTO_INCIDENT_PING_URL", raising=False)
    monkeypatch.delenv("BOT_MODE", raising=False)
    assert "demo-fapi" in _ping_url()


def test_ping_url_env_override(monkeypatch):
    """명시 override 는 그대로 우선(운영 유연성)."""
    monkeypatch.setenv("CRYPTO_INCIDENT_PING_URL", "https://example.test/ping")
    assert _ping_url() == "https://example.test/ping"


def test_ping_url_paper_falls_back_mainnet(monkeypatch):
    """paper(오프라인=모니터 무의미) → mainnet 폴백(거동 보존)."""
    from engine.observe.scanner.exchange_incident_monitor import _PING_URL_MAINNET
    monkeypatch.delenv("CRYPTO_INCIDENT_PING_URL", raising=False)
    monkeypatch.setenv("BOT_MODE", "paper")
    assert _ping_url() == _PING_URL_MAINNET


def test_exchange_critical_latency():
    monitor = ExchangeIncidentMonitor(pinger=_const_pinger(True, 6000.0))
    for _ in range(3):
        monitor.sample_health()
    report = monitor.check_health()
    assert report.severity == "critical"


def test_exchange_announcement_keyword_triggers_all_block():
    """공지 텍스트에 위험 키워드 → 무조건 all_block."""
    monitor = ExchangeIncidentMonitor(pinger=_const_pinger(True, 100.0))
    monitor.auto_trigger(
        announcement_texts=["Binance trading halt scheduled for emergency maintenance"]
    )
    assert is_kill_active() is True
    info = get_kill_info()
    assert info["mode"] == "all_block"
    # "trading halt" 키워드 매칭됨
    assert "trading_halt" in info["reason"]


def test_exchange_no_keyword_no_announcement_trigger():
    monitor = ExchangeIncidentMonitor(pinger=_const_pinger(True, 100.0))
    monitor.auto_trigger(announcement_texts=["BTC price hits new ATH today"])
    assert is_kill_active() is False


def test_exchange_recovery_resets_consecutive_fails():
    """실패 후 성공이 들어오면 consecutive_fails는 0으로."""
    monitor = ExchangeIncidentMonitor(history_size=10)
    monitor._history.append(HealthSample(0.0, None, False))
    monitor._history.append(HealthSample(0.0, None, False))
    monitor._history.append(HealthSample(0.0, 100.0, True))  # 회복
    report = monitor.check_health()
    assert report.consecutive_fails == 0
    assert report.severity == "ok"


# ── IMP-291: incident-origin 트립 auto-recover ─────────────────────────────

def _switching_pinger(samples):
    """호출마다 다음 HealthSample 반환 (마지막값 유지)."""
    state = {"i": 0}

    def _ping():
        i = min(state["i"], len(samples) - 1)
        state["i"] += 1
        success, latency = samples[i]
        return HealthSample(timestamp=0.0, latency_ms=latency, success=success)

    return _ping


def test_imp291_auto_recover_after_ok_ticks(monkeypatch):
    """outage 트립 후 health ok 가 N회 연속이면 킬스위치 자동 해제."""
    monkeypatch.setenv("CRYPTO_INCIDENT_AUTO_RECOVER", "1")
    monkeypatch.setenv("CRYPTO_INCIDENT_RECOVER_OK_TICKS", "3")
    monkeypatch.setenv("CRYPTO_INCIDENT_PING_FAIL_MIN_SEC", "0")  # F7: 지속조건 OFF(카운트만) — auto-recover 초점
    # 처음 5회 실패 → critical(all_block) 트립, 이후 ok
    samples = [(False, None)] * 5 + [(True, 100.0)] * 5
    monitor = ExchangeIncidentMonitor(pinger=_switching_pinger(samples), history_size=5)
    for _ in range(5):
        monitor.auto_trigger()
    assert is_kill_active() is True
    assert get_kill_info()["reason"].startswith("binance_outage")
    # ok tick 누적 — history(size5)가 ok 로 충분히 채워져 severity ok 되어야 함
    for _ in range(5):
        monitor.auto_trigger()
    assert is_kill_active() is False
    assert "auto-recover" in get_kill_info()["reason"]


def test_imp291_does_not_recover_non_health_reason(monkeypatch):
    """수동/공지 등 health-origin 아닌 트립은 자동 해제 금지."""
    monkeypatch.setenv("CRYPTO_INCIDENT_AUTO_RECOVER", "1")
    monkeypatch.setenv("CRYPTO_INCIDENT_RECOVER_OK_TICKS", "2")
    from engine.risk.risk.kill_switch import set_kill
    set_kill(active=True, reason="manual_admin_halt", mode="all_block")
    monitor = ExchangeIncidentMonitor(pinger=_const_pinger(True, 100.0), history_size=5)
    for _ in range(5):
        monitor.auto_trigger()
    # 수동 사유 → 그대로 유지
    assert is_kill_active() is True
    assert get_kill_info()["reason"] == "manual_admin_halt"


def test_imp291_auto_recover_disabled(monkeypatch):
    """플래그 OFF면 outage 트립이 자동 해제되지 않는다."""
    monkeypatch.setenv("CRYPTO_INCIDENT_AUTO_RECOVER", "0")
    monkeypatch.setenv("CRYPTO_INCIDENT_PING_FAIL_MIN_SEC", "0")  # F7: 지속조건 OFF(카운트만)
    samples = [(False, None)] * 5 + [(True, 100.0)] * 5
    monitor = ExchangeIncidentMonitor(pinger=_switching_pinger(samples), history_size=5)
    for _ in range(10):
        monitor.auto_trigger()
    assert is_kill_active() is True
    assert get_kill_info()["reason"].startswith("binance_outage")


def test_imp291_flapping_does_not_recover(monkeypatch):
    """S2: ok/fail flapping 은 '연속 health ok' 충족 못 해 자동 해제 안 됨."""
    monkeypatch.setenv("CRYPTO_INCIDENT_AUTO_RECOVER", "1")
    monkeypatch.setenv("CRYPTO_INCIDENT_RECOVER_OK_TICKS", "3")
    monkeypatch.setenv("CRYPTO_INCIDENT_PING_FAIL_COUNT", "3")   # F7: history_size=3 창에서 트립하도록 구 거동 문턱
    monkeypatch.setenv("CRYPTO_INCIDENT_PING_FAIL_MIN_SEC", "0")  # 지속조건 OFF(카운트만)
    # 5연속 실패로 트립 → 이후 ok/fail 교대 (최근 샘플 실패 시 카운터 리셋되어 3 못 채움)
    samples = [(False, None)] * 5 + [(True, 100.0), (False, None)] * 10
    monitor = ExchangeIncidentMonitor(pinger=_switching_pinger(samples), history_size=3)
    for _ in range(5):
        monitor.auto_trigger()
    assert is_kill_active() is True
    for _ in range(20):
        monitor.auto_trigger()
    assert is_kill_active() is True  # flapping → 회복 자격 없음


def test_imp291_reset_kill_if_reason_compare_and_clear():
    """S1: reason 불일치 시 해제 안 함, 일치 시에만 해제 (TOCTOU 방지 핵심)."""
    from engine.risk.risk.kill_switch import set_kill, reset_kill_if_reason
    set_kill(active=True, reason="binance_outage_consecutive_fails_5", mode="all_block")
    # 다른 reason 으로는 해제 불가 (그 사이 fresh kill 로 바뀐 상황 모사)
    assert reset_kill_if_reason("binance_outage_consecutive_fails_9") is False
    assert is_kill_active() is True
    # 정확히 일치할 때만 해제
    assert reset_kill_if_reason("binance_outage_consecutive_fails_5") is True
    assert is_kill_active() is False


def test_imp291_reset_kill_if_reason_inactive_noop():
    """비활성 상태면 compare-and-clear 는 no-op(False)."""
    from engine.risk.risk.kill_switch import reset_kill_if_reason, reset_kill
    reset_kill(reason="clean")
    assert reset_kill_if_reason("anything") is False
