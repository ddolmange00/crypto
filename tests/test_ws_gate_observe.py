"""WS-scalp 진입게이트 coverage 헬퍼(_log_ws_gate_observe) 테스트.

주인님 2026-06-08 #2: WS-scalp 경로가 execute_signal 에 snapshot 을 안 넘겨 reversal/SR
게이트가 통째 skip → observe 데이터 편향. 헬퍼가 두 게이트를 직접 호출해 같은 journal 에
source="ws_scalp" 마커로 기록 + observe=비행동(None) / enforce=차단사유 반환을 검증한다.

게이트 평가 자체는 reversal/SR 게이트 테스트가 커버 → 여기선 *헬퍼의 배선*(로깅 포맷·source
마커·observe vs enforce 반환·fail-soft)만 본다. 게이트 eval 은 monkeypatch."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import bot
import bot_app.scan_helpers as bot_scan_helpers  # P8 Tier5a: _ws_observe_journal 폴백 싱글톤이 bot_scan_helpers 로 이동
import bot_app.loops as bot_loops  # P8 Tier8: _log_ws_gate_observe/_log_ws_aux_gate_observe 가 bot_loops 로 이동
import engine.execute.execution.reversal_entry_gate as rev_gate
import engine.execute.execution.support_resistance_gate as sr_gate
from engine.learn.review.trade_journal import TradeJournal


@pytest.fixture
def journal_path(tmp_path):
    return tmp_path / "trade_journal.jsonl"


@pytest.fixture
def settings_stub(journal_path):
    return SimpleNamespace(journal_path=journal_path)


@pytest.fixture(autouse=True)
def _reset_ws_journal(monkeypatch, journal_path):
    # 헬퍼는 _state.journal(공유 인스턴스)을 우선 사용 → tmp 로 강제. 폴백 싱글톤도 tmp 로(격리).
    monkeypatch.setattr(bot._state, "journal", TradeJournal(journal_path))
    monkeypatch.setattr(bot_scan_helpers, "_ws_observe_journal", TradeJournal(journal_path))


def _sig(side="short"):
    return SimpleNamespace(side=side, symbol="BTCUSDT", entry_price=100.0, trade_style="scalp")


def _rev_result(would_block=True, blocks=False, reason="bullish_reversal_short_block"):
    return SimpleNamespace(
        would_block=would_block, blocks=blocks, reason=reason,
        direction="bullish_flip", horizon="short_term", kind="confirmed", confidence=0.8,
    )


def _sr_result(would_block=True, blocks=False, reason="short_into_major_support"):
    return SimpleNamespace(
        would_block=would_block, blocks=blocks, reason=reason,
        level_type="PDL", level_price=99.5, distance_pct=0.4,
    )


def _read(journal_path):
    if not journal_path.exists():
        return []
    return [json.loads(line) for line in journal_path.read_text().splitlines() if line.strip()]


def _patch_rev(monkeypatch, result):
    # [재설계 2026-06-15] reversal 게이트 mode 토글 폐기 → 상시 enforce. result(would_block/blocks)가 구동.
    monkeypatch.setattr(rev_gate, "evaluate_reversal_entry_gate", lambda sig, snap: result)


def _patch_sr(monkeypatch, result):
    # [재설계 2026-06-15] SR 게이트 mode 토글 폐기 → 상시 enforce. result(would_block/blocks)가 직접 구동.
    monkeypatch.setattr(sr_gate, "evaluate_sr_entry_gate", lambda sig, snap: result)


def test_observe_logs_but_does_not_block(monkeypatch, settings_stub, journal_path):
    _patch_rev(monkeypatch, _rev_result(would_block=True, blocks=False))
    _patch_sr(monkeypatch, _sr_result(would_block=False, blocks=False))
    out = bot._log_ws_gate_observe(_sig("short"), SimpleNamespace(), settings_stub)
    assert out is None  # observe = 비행동(진입 허용)
    events = _read(journal_path)
    assert len(events) == 1
    ev = events[0]
    assert ev["event_type"] == "reversal_gate_observe"
    assert ev["payload"]["source"] == "ws_scalp"
    assert ev["payload"]["enforced"] is False
    assert ev["payload"]["symbol"] == "BTCUSDT"


def test_enforce_returns_block_reason(monkeypatch, settings_stub, journal_path):
    _patch_rev(monkeypatch, _rev_result(would_block=True, blocks=True))
    _patch_sr(monkeypatch, _sr_result(would_block=False))
    out = bot._log_ws_gate_observe(_sig("short"), SimpleNamespace(), settings_stub)
    assert out == "bullish_reversal_short_block"  # enforce = 차단 사유 반환
    events = _read(journal_path)
    assert len(events) == 1
    assert events[0]["event_type"] == "signal_blocked"
    assert events[0]["payload"]["enforced"] is True


def test_reversal_enforce_short_circuits_sr(monkeypatch, settings_stub, journal_path):
    # reversal enforce-block 이면 SR 평가 안 함(executor 와 동일: 첫 차단 return).
    _patch_rev(monkeypatch, _rev_result(would_block=True, blocks=True))
    _sr_called = {"hit": False}

    def _sr_eval(sig, snap):
        _sr_called["hit"] = True
        return _sr_result()

    monkeypatch.setattr(sr_gate, "evaluate_sr_entry_gate", _sr_eval)
    out = bot._log_ws_gate_observe(_sig("short"), SimpleNamespace(), settings_stub)
    assert out == "bullish_reversal_short_block"
    assert _sr_called["hit"] is False  # short-circuit


def test_sr_block_logged_with_source(monkeypatch, settings_stub, journal_path):
    # [재설계] SR 상시 enforce — would_block→blocks → signal_blocked + 차단사유 반환.
    _patch_rev(monkeypatch, _rev_result(would_block=False))
    _patch_sr(monkeypatch, _sr_result(would_block=True, blocks=True))
    out = bot._log_ws_gate_observe(_sig("short"), SimpleNamespace(), settings_stub)
    assert out == "short_into_major_support"
    events = _read(journal_path)
    assert len(events) == 1
    assert events[0]["event_type"] == "signal_blocked"
    assert events[0]["payload"]["source"] == "ws_scalp"
    assert events[0]["payload"]["level_type"] == "PDL"


def test_reversal_observe_then_sr_block(monkeypatch, settings_stub, journal_path):
    # reversal observe(비차단) → SR block(차단). 2 이벤트(reversal_gate_observe + signal_blocked), SR 사유 반환.
    _patch_rev(monkeypatch, _rev_result(would_block=True, blocks=False))
    _patch_sr(monkeypatch, _sr_result(would_block=True, blocks=True))
    out = bot._log_ws_gate_observe(_sig("short"), SimpleNamespace(), settings_stub)
    assert out == "short_into_major_support"
    types = [e["event_type"] for e in _read(journal_path)]
    assert "reversal_gate_observe" in types and "signal_blocked" in types


def test_no_block_no_events(monkeypatch, settings_stub, journal_path):
    _patch_rev(monkeypatch, _rev_result(would_block=False))
    _patch_sr(monkeypatch, _sr_result(would_block=False))
    out = bot._log_ws_gate_observe(_sig("short"), SimpleNamespace(), settings_stub)
    assert out is None
    assert _read(journal_path) == []


def test_gate_exception_fail_open(monkeypatch, settings_stub, journal_path):
    # additive 보호: 게이트 예외는 fail-OPEN(진입 허용=None) + 흐름 무중단.
    def _boom(sig, snap):
        raise RuntimeError("classifier down")

    monkeypatch.setattr(rev_gate, "evaluate_reversal_entry_gate", _boom)
    _patch_sr(monkeypatch, _sr_result(would_block=False))   # SR 도달 시 허용(reversal 예외 후)
    out = bot._log_ws_gate_observe(_sig("short"), SimpleNamespace(), settings_stub)
    assert out is None  # fail-open: 차단 안 함


def test_would_block_false_logs_nothing(monkeypatch, settings_stub, journal_path):
    # 게이트가 충돌 미감지(would_block=False) → 이벤트 기록 안 함.
    _patch_rev(monkeypatch, _rev_result(would_block=False))
    _patch_sr(monkeypatch, _sr_result(would_block=False))
    out = bot._log_ws_gate_observe(_sig("short"), SimpleNamespace(), settings_stub)
    assert out is None
    assert _read(journal_path) == []


# ── #3 (주인님 2026-06-08): WS aux-gate observe (news/alt/micro/ADX) ──────────
import engine.decide.signal.alt_gate as alt_gate_mod
import engine.decide.signal.tiered_micro_scorer as micro_mod
import engine.decide.signal.tier_entry_filter as tef_mod
import engine.decide.signal.tier_classifier as tier_mod


@pytest.fixture
def _patch_aux_all_pass(monkeypatch):
    """모든 aux 게이트를 '통과'(no-block)로 고정 — 개별 테스트가 하나만 block 으로 override."""
    monkeypatch.setattr(bot_loops, "_evaluate_news_entry_gate", lambda sig: (False, ""))
    monkeypatch.setattr(alt_gate_mod, "evaluate_alt_gate",
                        lambda sig, snap, btc: SimpleNamespace(passed=True, block_reason="", block_kind="", tier="btc"))
    monkeypatch.setattr(micro_mod, "check_micro_hard_block", lambda micro, tier, side: False)
    monkeypatch.setattr(tef_mod, "check_adx_tier", lambda snap, tier: (False, 0, ""))
    monkeypatch.setattr(tier_mod, "classify_symbol_tier", lambda sym: "btc")


def _ws_snap(microstructure=None):
    return SimpleNamespace(microstructure=microstructure)


def test_aux_all_pass_no_events(monkeypatch, settings_stub, journal_path, _patch_aux_all_pass):
    out = bot._log_ws_aux_gate_observe(_sig("short"), _ws_snap(), settings_stub)
    assert out is None  # observe-only, 반환 없음
    assert _read(journal_path) == []


def test_aux_news_block_logged(monkeypatch, settings_stub, journal_path, _patch_aux_all_pass):
    monkeypatch.setattr(bot_loops, "_evaluate_news_entry_gate", lambda sig: (True, "news_gate:fomc:impact=5"))
    bot._log_ws_aux_gate_observe(_sig("short"), _ws_snap(), settings_stub)
    evs = _read(journal_path)
    assert len(evs) == 1
    assert evs[0]["event_type"] == "news_gate_observe"
    assert evs[0]["payload"]["source"] == "ws_scalp"
    assert "fomc" in evs[0]["payload"]["reason"]


def test_aux_alt_block_logged(monkeypatch, settings_stub, journal_path, _patch_aux_all_pass):
    monkeypatch.setattr(bot_loops, "_last_snapshots", {"BTCUSDT": _ws_snap()}, raising=False)
    monkeypatch.setattr(alt_gate_mod, "evaluate_alt_gate",
                        lambda sig, snap, btc: SimpleNamespace(passed=False, block_reason="alt_funding_extreme", block_kind="funding", tier="small_alt"))
    bot._log_ws_aux_gate_observe(_sig("short"), _ws_snap(), settings_stub)
    evs = _read(journal_path)
    assert len(evs) == 1 and evs[0]["event_type"] == "alt_gate_observe"
    assert evs[0]["payload"]["kind"] == "funding" and evs[0]["payload"]["source"] == "ws_scalp"


def test_aux_micro_block_logged(monkeypatch, settings_stub, journal_path, _patch_aux_all_pass):
    monkeypatch.setattr(micro_mod, "check_micro_hard_block", lambda micro, tier, side: True)
    bot._log_ws_aux_gate_observe(_sig("short"), _ws_snap(microstructure={"obi": 0.9}), settings_stub)
    evs = _read(journal_path)
    assert len(evs) == 1 and evs[0]["event_type"] == "micro_gate_observe"
    assert evs[0]["payload"]["source"] == "ws_scalp"


def test_aux_micro_skipped_when_no_microstructure(monkeypatch, settings_stub, journal_path, _patch_aux_all_pass):
    # microstructure 없으면 micro 게이트 평가 자체 skip(이벤트 없음).
    monkeypatch.setattr(micro_mod, "check_micro_hard_block", lambda micro, tier, side: True)
    bot._log_ws_aux_gate_observe(_sig("short"), _ws_snap(microstructure=None), settings_stub)
    assert _read(journal_path) == []


def test_aux_adx_block_logged(monkeypatch, settings_stub, journal_path, _patch_aux_all_pass):
    monkeypatch.setattr(tef_mod, "check_adx_tier", lambda snap, tier: (True, 0, "ADX<18 weak-trend hardblock"))
    bot._log_ws_aux_gate_observe(_sig("short"), _ws_snap(), settings_stub)
    evs = _read(journal_path)
    assert len(evs) == 1 and evs[0]["event_type"] == "adx_gate_observe"
    assert "ADX" in evs[0]["payload"]["reason"]


def test_aux_failsoft_on_gate_exception(monkeypatch, settings_stub, journal_path, _patch_aux_all_pass):
    # 한 게이트가 raise 해도 다른 게이트 관측 + 흐름 무중단(fail-soft).
    def _boom(sig):
        raise RuntimeError("news down")
    monkeypatch.setattr(bot_loops, "_evaluate_news_entry_gate", _boom)
    monkeypatch.setattr(tef_mod, "check_adx_tier", lambda snap, tier: (True, 0, "adx block"))
    # raise 안 하고 정상 반환 + adx 이벤트는 기록.
    bot._log_ws_aux_gate_observe(_sig("short"), _ws_snap(), settings_stub)
    evs = _read(journal_path)
    assert [e["event_type"] for e in evs] == ["adx_gate_observe"]


def test_aux_never_blocks_returns_none(monkeypatch, settings_stub, journal_path, _patch_aux_all_pass):
    # 모든 게이트가 block 이어도 헬퍼는 None(observe-only, 절대 차단 안 함).
    monkeypatch.setattr(bot_loops, "_evaluate_news_entry_gate", lambda sig: (True, "x"))
    monkeypatch.setattr(tef_mod, "check_adx_tier", lambda snap, tier: (True, 0, "y"))
    out = bot._log_ws_aux_gate_observe(_sig("short"), _ws_snap(), settings_stub)
    assert out is None


# ── alt_gate observe 내부 BLOCK 로그 억제 (Codex S2 2026-06-08) ───────────────
import logging as _logging_t


def test_ws_alt_observe_filter_is_threadlocal():
    f = bot_loops._WSAltObserveLogFilter()
    rec = _logging_t.LogRecord("engine.decide.signal.alt_gate", _logging_t.INFO, "", 0,
                               "[alt_gate] BLOCK BTC short — r", (), None)
    bot_loops._ws_alt_observe_tls.active = False
    assert f.filter(rec) is True     # 비활성 → 로그 통과
    bot_loops._ws_alt_observe_tls.active = True
    assert f.filter(rec) is False    # 활성 → 억제
    bot_loops._ws_alt_observe_tls.active = False


def test_aux_alt_observe_clears_flag_after(monkeypatch, settings_stub, _patch_aux_all_pass):
    monkeypatch.setattr(bot_loops, "_last_snapshots", {"BTCUSDT": _ws_snap()}, raising=False)
    monkeypatch.setattr(alt_gate_mod, "evaluate_alt_gate",
                        lambda s, sn, b: SimpleNamespace(passed=False, block_reason="r", block_kind="k", tier="btc"))
    bot_loops._ws_alt_observe_tls.active = False
    bot._log_ws_aux_gate_observe(_sig("short"), _ws_snap(), settings_stub)
    assert getattr(bot_loops._ws_alt_observe_tls, "active", False) is False   # 호출 후 항상 클리어


def test_aux_alt_observe_clears_flag_on_exception(monkeypatch, settings_stub, _patch_aux_all_pass):
    monkeypatch.setattr(bot_loops, "_last_snapshots", {"BTCUSDT": _ws_snap()}, raising=False)

    def _boom(s, sn, b):
        raise RuntimeError("alt down")

    monkeypatch.setattr(alt_gate_mod, "evaluate_alt_gate", _boom)
    bot_loops._ws_alt_observe_tls.active = False
    bot._log_ws_aux_gate_observe(_sig("short"), _ws_snap(), settings_stub)
    assert getattr(bot_loops._ws_alt_observe_tls, "active", False) is False   # 예외에도 finally 로 클리어
