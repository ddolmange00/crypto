"""AB-0025 — 뉴스 high-severity → scenario force-refresh 트리거 테스트.

순수 평가 모듈(engine.observe.scanner.news_force_refresh) + bot.py 배선(observe/enforce/off)을 검증.
핵심 안전 주장: observe 모드는 journal 기록만 하고 orchestrator(force-refresh)를 호출하지 않는다.
"""
from dataclasses import dataclass, field
from typing import Tuple

import pytest

from engine.observe.scanner.news_force_refresh import (
    NewsRefreshTrigger,
    evaluate_news_triggers,
    news_refresh_min_impact,
    news_refresh_mode,
    reset_dedup,
)


@dataclass
class _FakeSnap:
    symbol: str
    news: Tuple[dict, ...] = field(default_factory=tuple)


def _news(headline, provider="finnhub", **extra):
    d = {"headline": headline, "provider": provider}
    d.update(extra)
    return d


@pytest.fixture(autouse=True)
def _reset_dedup():
    reset_dedup()
    yield
    reset_dedup()


# ── 순수 평가: severity 임계 ────────────────────────────────────────────────
def test_high_severity_hack_triggers():
    snaps = [_FakeSnap("BTCUSDT", (_news("Major exchange hack drains $200M"),))]
    trigs = evaluate_news_triggers(snaps, now_ts=1000.0)
    assert len(trigs) == 1
    assert trigs[0].impact == 80
    assert trigs[0].category == "hack"
    assert trigs[0].symbol == "BTCUSDT"
    assert trigs[0].provider == "finnhub"


def test_halt_at_threshold_boundary_triggers():
    # halt=70 == default min_impact 70 → 통과(>=).
    snaps = [_FakeSnap("ETHUSDT", (_news("Exchange to halt withdrawals"),))]
    trigs = evaluate_news_triggers(snaps, now_ts=1000.0)
    assert len(trigs) == 1 and trigs[0].impact == 70 and trigs[0].category == "halt"


def test_delist_triggers():
    snaps = [_FakeSnap("XRPUSDT", (_news("Token faces delist amid bankruptcy"),))]
    trigs = evaluate_news_triggers(snaps, now_ts=1000.0)
    assert len(trigs) == 1 and trigs[0].impact == 75 and trigs[0].category == "delist"


def test_regulation_below_threshold_no_trigger():
    # regulation=60 < 70 → 트리거 안 함.
    snaps = [_FakeSnap("BTCUSDT", (_news("SEC lawsuit against exchange"),))]
    assert evaluate_news_triggers(snaps, now_ts=1000.0) == []


def test_approval_below_threshold_no_trigger():
    # approval=50 < 70.
    snaps = [_FakeSnap("BTCUSDT", (_news("Company announces approval milestone"),))]
    assert evaluate_news_triggers(snaps, now_ts=1000.0) == []


def test_no_keyword_no_trigger():
    snaps = [_FakeSnap("BTCUSDT", (_news("Bitcoin trades sideways in quiet session"),))]
    assert evaluate_news_triggers(snaps, now_ts=1000.0) == []


# ── defensive-news FP 필터 (AB-0025 enforce 채점 후속) ────────────────────────
from engine.observe.scanner.news_force_refresh import is_defensive_news


def test_defensive_news_observed_FP_filtered():
    # 관측된 FP: rescue/white-hat 헤드라인은 hack/exploit 키워드를 담아도 force-refresh skip.
    snaps = [_FakeSnap("ETHUSDT", (
        _news("Bored Ape Maker Yuga Labs Rescues Dozens of Ethereum NFTs From Exploit"),
        _news("White hats rescue $500K from Flooring Protocol exploit"),
    ))]
    assert evaluate_news_triggers(snaps, now_ts=1000.0) == []


def test_defensive_news_real_threat_still_triggers():
    # 활성 위협(방어/무산 키워드 없음)은 그대로 발화.
    snaps = [_FakeSnap("BTCUSDT", (
        _news("Major exchange hacked, $50M drained from hot wallet"),
    ))]
    trigs = evaluate_news_triggers(snaps, now_ts=1000.0)
    assert len(trigs) == 1 and trigs[0].category == "hack"


def test_defensive_news_averted_thwarted():
    snaps = [_FakeSnap("BTCUSDT", (_news("Security team thwarted exchange hack attempt"),))]
    assert evaluate_news_triggers(snaps, now_ts=1000.0) == []
    snaps2 = [_FakeSnap("ETHUSDT", (_news("Major exploit averted by white hat"),))]
    assert evaluate_news_triggers(snaps2, now_ts=1000.0) == []


def test_defensive_filter_off_rollback():
    # flag OFF → FP 도 발화(기존 동작 byte-identical 롤백).
    snaps = [_FakeSnap("ETHUSDT", (_news("Yuga Labs Rescues NFTs From Exploit"),))]
    trigs = evaluate_news_triggers(snaps, now_ts=1000.0, defensive_filter=False)
    assert len(trigs) == 1 and trigs[0].impact == 80


def test_is_defensive_news_helper():
    assert is_defensive_news("White hat rescues funds from exploit") is True
    assert is_defensive_news("whitehat averted the hack") is True
    assert is_defensive_news("attack thwarted") is True
    assert is_defensive_news("plot foiled by team") is True
    # 활성 위협 = 방어 키워드 없음 → False
    assert is_defensive_news("Exchange hacked, funds drained") is False
    assert is_defensive_news("Token delisted amid bankruptcy") is False
    assert is_defensive_news("") is False


# ── dedup (TTL) ──────────────────────────────────────────────────────────────
def test_dedup_same_headline_within_ttl():
    snaps = [_FakeSnap("BTCUSDT", (_news("Exchange hack confirmed"),))]
    assert len(evaluate_news_triggers(snaps, now_ts=1000.0)) == 1
    # 100s < 180 TTL → 중복 차단
    assert evaluate_news_triggers(snaps, now_ts=1100.0) == []


def test_dedup_expires_after_ttl(monkeypatch):
    # TTL 을 짧게(100s) 고정해 만료 동작을 결정적으로 검증(default 6h 와 무관).
    monkeypatch.setenv("CRYPTO_NEWS_REFRESH_DEDUP_TTL_SEC", "100")
    snaps = [_FakeSnap("BTCUSDT", (_news("Exchange hack confirmed"),))]
    assert len(evaluate_news_triggers(snaps, now_ts=1000.0)) == 1
    # 50s < 100 TTL → 중복 차단
    assert evaluate_news_triggers(snaps, now_ts=1050.0) == []
    # 101s > 100 TTL → 재발화
    assert len(evaluate_news_triggers(snaps, now_ts=1101.0)) == 1


def test_dedup_default_ttl_is_6h():
    # AB-0025 enforce 채점 수정: default TTL = 6h(헤드라인 1건당 ~1회 발화).
    from engine.observe.scanner.news_force_refresh import _DEFAULT_DEDUP_TTL_SEC
    assert _DEFAULT_DEDUP_TTL_SEC == 21600.0
    # default 하 동일 헤드라인은 3분 후에도(스캔 재노출) 재발화 안 함(구 180s 버그 회귀 방지).
    snaps = [_FakeSnap("ETHUSDT", (_news("Exchange hack drains funds"),))]
    assert len(evaluate_news_triggers(snaps, now_ts=2000.0)) == 1
    assert evaluate_news_triggers(snaps, now_ts=2000.0 + 184) == []  # 구 버그면 여기서 재발화


def test_dedup_per_symbol_scoped():
    # 같은 헤드라인이 BTC/ETH 스냅샷에 각각 → symbol 스코프 키라 둘 다 발화.
    snaps = [
        _FakeSnap("BTCUSDT", (_news("Market-wide exchange hack alert"),)),
        _FakeSnap("ETHUSDT", (_news("Market-wide exchange hack alert"),)),
    ]
    trigs = evaluate_news_triggers(snaps, now_ts=1000.0)
    assert len(trigs) == 2
    assert {t.symbol for t in trigs} == {"BTCUSDT", "ETHUSDT"}


def test_dedup_seen_set_hard_capped():
    # Codex S2 수정 검증: TTL 내 유니크 헤드라인이 cap 초과해도 seen-set 이 하드캡됨.
    from engine.observe.scanner import news_force_refresh as nfr
    # 600개 유니크 high-severity 헤드라인을 같은 now_ts(전부 비만료)로 주입.
    snaps = [
        _FakeSnap(f"SYM{i}USDT", (_news(f"exchange hack incident number {i}"),))
        for i in range(600)
    ]
    trigs = evaluate_news_triggers(snaps, now_ts=1000.0)
    assert len(trigs) == 600  # 전부 신규 → 전부 트리거
    # seen-set 은 _SEEN_MAX(+여유) 이하로 하드캡 (무한증가 차단).
    assert len(nfr._seen) <= nfr._SEEN_MAX + 1


def test_dedup_disabled_flag():
    snaps = [_FakeSnap("BTCUSDT", (_news("Exchange hack confirmed"),))]
    assert len(evaluate_news_triggers(snaps, now_ts=1000.0, dedup=False)) == 1
    assert len(evaluate_news_triggers(snaps, now_ts=1000.0, dedup=False)) == 1


def test_below_threshold_not_marked_in_dedup():
    # 임계 미달은 dedup 마킹 전에 skip → 임계 낮추면 같은 now_ts 라도 발화 가능.
    snaps = [_FakeSnap("BTCUSDT", (_news("Company announces approval milestone"),))]
    assert evaluate_news_triggers(snaps, now_ts=1000.0) == []  # 50 < 70
    trigs = evaluate_news_triggers(snaps, now_ts=1000.0, min_impact=50)
    assert len(trigs) == 1 and trigs[0].impact == 50


# ── 견고성/정렬 ──────────────────────────────────────────────────────────────
def test_malformed_items_skipped():
    snaps = [_FakeSnap("BTCUSDT", (
        "not a dict",
        {"headline": ""},
        {"no_headline": "x"},
        {"headline": "exploit discovered in bridge"},
    ))]
    trigs = evaluate_news_triggers(snaps, now_ts=1000.0)
    assert len(trigs) == 1 and trigs[0].category == "hack"


def test_empty_inputs():
    assert evaluate_news_triggers([], now_ts=1000.0) == []
    assert evaluate_news_triggers([_FakeSnap("BTCUSDT", ())], now_ts=1000.0) == []


def test_sorted_by_impact_desc():
    snaps = [_FakeSnap("BTCUSDT", (
        _news("trading halt suspended"),            # halt 70
        _news("major hack exploit drained"),         # hack 80
        _news("delist notice bankruptcy filing"),    # delist 75
    ))]
    trigs = evaluate_news_triggers(snaps, now_ts=1000.0)
    assert [t.impact for t in trigs] == [80, 75, 70]


def test_headline_normalized_and_trimmed():
    long_hl = "hack " + "x" * 400
    snaps = [_FakeSnap("BTCUSDT", (_news("hack   exploit\n\tstolen   funds"),))]
    trigs = evaluate_news_triggers(snaps, now_ts=1000.0)
    assert "  " not in trigs[0].headline  # whitespace collapsed
    snaps2 = [_FakeSnap("ETHUSDT", (_news(long_hl),))]
    trigs2 = evaluate_news_triggers(snaps2, now_ts=1000.0)
    assert len(trigs2[0].headline) <= 200


# ── env 파싱 ─────────────────────────────────────────────────────────────────
def test_mode_default_observe(monkeypatch):
    monkeypatch.delenv("CRYPTO_NEWS_FORCE_REFRESH_MODE", raising=False)
    assert news_refresh_mode() == "observe"


def test_mode_off_variants(monkeypatch):
    for v in ("off", "0", "false", "no", ""):
        monkeypatch.setenv("CRYPTO_NEWS_FORCE_REFRESH_MODE", v)
        assert news_refresh_mode() == "off"


def test_mode_enforce(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_FORCE_REFRESH_MODE", "ENFORCE")
    assert news_refresh_mode() == "enforce"


def test_mode_garbage_defaults_observe(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_FORCE_REFRESH_MODE", "garbage")
    assert news_refresh_mode() == "observe"


def test_min_impact_env_parsing(monkeypatch):
    monkeypatch.setenv("CRYPTO_NEWS_REFRESH_MIN_IMPACT", "55")
    assert news_refresh_min_impact() == 55
    monkeypatch.setenv("CRYPTO_NEWS_REFRESH_MIN_IMPACT", "abc")
    assert news_refresh_min_impact() == 70
    monkeypatch.setenv("CRYPTO_NEWS_REFRESH_MIN_IMPACT", "0")
    assert news_refresh_min_impact() == 70
    monkeypatch.setenv("CRYPTO_NEWS_REFRESH_MIN_IMPACT", "")
    assert news_refresh_min_impact() == 70


# ── bot.py 배선 (observe=무행동·enforce=force-refresh·off=no-op) ─────────────
def test_bot_wiring_observe_records_no_orchestrator(monkeypatch):
    import bot_app.scan_helpers as bot  # P8 Tier5a: _maybe_news_force_refresh/_get_ws_observe_journal 이동
    import engine.learn.ai_native as ain
    monkeypatch.setenv("CRYPTO_NEWS_FORCE_REFRESH_MODE", "observe")

    events = []

    class _J:
        def append_event(self, et, payload):
            events.append((et, payload))

    refresh_calls = []

    class _Orch:
        def request_scenario_refresh(self, reason=""):
            refresh_calls.append(reason)

    monkeypatch.setattr(bot, "_get_ws_observe_journal", lambda settings: _J())
    monkeypatch.setattr(ain, "get_default_orchestrator", lambda *a, **k: _Orch())

    snaps = [_FakeSnap("BTCUSDT", (_news("Exchange hack drains funds"),))]
    n = bot._maybe_news_force_refresh(snaps, settings=object())

    assert n == 1
    assert len(events) == 1
    assert events[0][0] == "news_force_refresh_observe"
    assert events[0][1]["enforced"] is False
    assert events[0][1]["source"] == "news_gate"
    # 핵심 안전 주장: observe 는 orchestrator(force-refresh)를 호출하지 않는다.
    assert refresh_calls == []


def test_bot_wiring_enforce_calls_orchestrator(monkeypatch):
    import bot_app.scan_helpers as bot  # P8 Tier5a: _maybe_news_force_refresh/_get_ws_observe_journal 이동
    import engine.learn.ai_native as ain
    monkeypatch.setenv("CRYPTO_NEWS_FORCE_REFRESH_MODE", "enforce")

    events = []

    class _J:
        def append_event(self, et, payload):
            events.append((et, payload))

    refresh_calls = []

    class _Orch:
        def request_scenario_refresh(self, reason=""):
            refresh_calls.append(reason)

    monkeypatch.setattr(bot, "_get_ws_observe_journal", lambda settings: _J())
    monkeypatch.setattr(ain, "get_default_orchestrator", lambda *a, **k: _Orch())

    snaps = [_FakeSnap("BTCUSDT", (_news("Exchange hack drains funds"),))]
    n = bot._maybe_news_force_refresh(snaps, settings=object())

    assert n == 1
    assert events[0][0] == "news_force_refresh"
    assert events[0][1]["enforced"] is True
    assert len(refresh_calls) == 1
    assert refresh_calls[0].startswith("news:hack:")


def test_bot_wiring_off_noop(monkeypatch):
    import bot_app.scan_helpers as bot  # P8 Tier5a: _maybe_news_force_refresh/_get_ws_observe_journal 이동
    import engine.learn.ai_native as ain
    monkeypatch.setenv("CRYPTO_NEWS_FORCE_REFRESH_MODE", "off")

    refresh_calls = []

    class _Orch:
        def request_scenario_refresh(self, reason=""):
            refresh_calls.append(reason)

    monkeypatch.setattr(ain, "get_default_orchestrator", lambda *a, **k: _Orch())

    snaps = [_FakeSnap("BTCUSDT", (_news("Exchange hack drains funds"),))]
    n = bot._maybe_news_force_refresh(snaps, settings=object())
    assert n == 0
    assert refresh_calls == []


def test_bot_wiring_enforce_orchestrator_none_safe(monkeypatch):
    # 싱글톤 미초기화(None) 면 enforce 라도 fail-soft(예외 없음, count 반환).
    import bot_app.scan_helpers as bot  # P8 Tier5a: _maybe_news_force_refresh/_get_ws_observe_journal 이동
    import engine.learn.ai_native as ain
    monkeypatch.setenv("CRYPTO_NEWS_FORCE_REFRESH_MODE", "enforce")

    class _J:
        def append_event(self, et, payload):
            pass

    monkeypatch.setattr(bot, "_get_ws_observe_journal", lambda settings: _J())
    monkeypatch.setattr(ain, "get_default_orchestrator", lambda *a, **k: None)

    snaps = [_FakeSnap("BTCUSDT", (_news("Exchange hack drains funds"),))]
    n = bot._maybe_news_force_refresh(snaps, settings=object())
    assert n == 1  # 트리거는 셈, force-refresh 는 no-op(싱글톤 없음)
