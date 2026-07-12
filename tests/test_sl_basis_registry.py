"""IMP-280 (3d) — sl_basis 정직 라벨 레지스트리 + 파이프라인 배선 테스트."""
from __future__ import annotations

import json

import pytest

from trade.levels import basis as slb
from trade.learn.trade_logger import TradeLogger


@pytest.fixture(autouse=True)
def _enable_sl_basis(monkeypatch):
    # .env 누수 차단 + 기본 ON 명시 (default ON 가정 테스트)
    monkeypatch.setenv("CRYPTO_SL_BASIS_ENABLED", "1")


# ─── 레지스트리 핵심 라벨 (감사 근거와 일치해야) ────────────────────────────

def test_resolve_known_engines():
    assert slb.resolve_sl_basis("TrendPullback") == "atr"
    assert slb.resolve_sl_basis("Tier1OBIExtreme") == "pct"
    assert slb.resolve_sl_basis("LiquidityGap") == "liq"
    assert slb.resolve_sl_basis("WyckoffSpring") == "combined:swing+atr"
    assert slb.resolve_sl_basis("Day5m") == "combined:supertrend+atr"
    assert slb.resolve_sl_basis("FibonacciPullback") == "combined:fib+atr"
    assert slb.resolve_sl_basis("AlBrooks2ndEntry") == "inherited"


def test_resolve_unknown_returns_empty_not_fabricated():
    # 날조 금지 — 미등록 엔진은 "" (추정 라벨 X)
    assert slb.resolve_sl_basis("NonexistentEngine") == ""
    assert slb.resolve_sl_basis("") == ""


def test_disabled_flag_suppresses_label(monkeypatch):
    monkeypatch.setenv("CRYPTO_SL_BASIS_ENABLED", "0")
    assert slb.resolve_sl_basis("TrendPullback") == ""
    assert slb.executed_sl_basis("TrendPullback", True) == ""


def test_executed_basis_persona_override_wins():
    # persona override 시 native(atr/pct/…) 가 아니라 persona_atr (실집행 stop 근거)
    assert slb.executed_sl_basis("TrendPullback", True) == "persona_atr"
    assert slb.executed_sl_basis("Tier1OBIExtreme", True) == "persona_atr"
    assert slb.PERSONA_OVERRIDE_BASIS == "persona_atr"


def test_executed_basis_no_override_is_native():
    assert slb.executed_sl_basis("WyckoffSpring", False) == "combined:swing+atr"
    assert slb.executed_sl_basis("UnknownX", False) == ""


def test_registry_covers_all_runtime_engine_names():
    """모든 런타임 engine_name 리터럴이 레지스트리에 매핑돼야 (미상 라벨 방지).

    W5-S8(2026-07-12): 구 스캔 루트 engine/decide/signal 소멸(빈 glob = silent scan-break)
    → 엔진 정본 trade/strategy/engines(+multi_tf, W2-S4 이주) + 조립층 trade/strategy 루트로 재배선.
    """
    import re
    from pathlib import Path
    strategy_root = Path(__file__).resolve().parent.parent / "trade" / "strategy"
    engines_root = strategy_root / "engines"
    scan_dirs = (strategy_root, engines_root, engines_root / "multi_tf")
    names = set()
    scanned = 0
    for d in scan_dirs:
        for p in d.glob("*.py"):
            scanned += 1
            for m in re.finditer(r'engine_name="([^"]+)"', p.read_text(encoding="utf-8")):
                names.add(m.group(1))
    assert scanned > 0, "스캔 루트가 비었음(silent scan-break) — 경로 재확인 필요"
    missing = names - set(slb.SL_BASIS_BY_ENGINE.keys())
    assert not missing, f"레지스트리 미매핑 엔진: {sorted(missing)}"


# ─── trade_log open 레코드 저장 ──────────────────────────────────────────

def test_trade_log_stores_sl_basis(tmp_path):
    tl = TradeLogger(log_path=tmp_path / "log.json")
    tl.log_trade(symbol="BTCUSDT", side="BUY", direction="LONG", qty=0.1, price=70000.0,
                 signal="TrendPullback", sl_basis="atr")
    rows = json.loads((tmp_path / "log.json").read_text())
    opener = [r for r in rows if r.get("side") == "BUY"][0]
    assert opener["sl_basis"] == "atr"


def test_trade_log_omits_empty_sl_basis(tmp_path):
    # "" 면 키 자체 생략 (날조/노이즈 방지)
    tl = TradeLogger(log_path=tmp_path / "log.json")
    tl.log_trade(symbol="ETHUSDT", side="BUY", direction="LONG", qty=0.1, price=3000.0,
                 signal="TrendPullback", sl_basis="")
    rows = json.loads((tmp_path / "log.json").read_text())
    opener = [r for r in rows if r.get("side") == "BUY"][0]
    assert "sl_basis" not in opener


# ─── persona 라우터 chokepoint stamp (bot.py) ────────────────────────────

def test_persona_router_stamps_native_when_not_applied(monkeypatch):
    """persona 미적용 → signal.sl_basis = 엔진 native."""
    import bot
    from trade.strategy.engines.trend_pullback import TradeSignal
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=70000.0,
                      stop_loss=69000.0, take_profit_1=72000.0, take_profit_2=73000.0,
                      reason="x", engine_name="WyckoffSpring")
    # apply_persona_to_signal 가 (signal, None) 반환하도록 강제 → 미적용
    monkeypatch.setattr(
        "trade.manage.persona_classifier.apply_persona_to_signal",
        lambda s, snap: (s, None))
    out = bot._apply_persona_router_to_signal(sig, snapshot=None)
    assert out.sl_basis == "combined:swing+atr"


def test_persona_router_stamps_persona_atr_when_applied(monkeypatch):
    """persona 적용(override) → signal.sl_basis = persona_atr (native 아님)."""
    import bot
    from trade.strategy.engines.trend_pullback import TradeSignal
    sig = TradeSignal(symbol="BTCUSDT", side="long", entry_price=70000.0,
                      stop_loss=69000.0, take_profit_1=72000.0, take_profit_2=73000.0,
                      reason="x", engine_name="WyckoffSpring")
    import dataclasses
    routed = dataclasses.replace(sig, stop_loss=68500.0)  # persona 가 SL 재산출했다고 가정

    def _fake(s, snap):
        return routed, "SCALP_BURST"

    monkeypatch.setattr(
        "trade.manage.persona_classifier.apply_persona_to_signal", _fake)
    out = bot._apply_persona_router_to_signal(sig, snapshot=None)
    assert out.sl_basis == "persona_atr"


# ─── 다운스트림 last-writer 재스탬프 (LLM / 거리플로어) ──────────────────────

def test_override_basis_labels():
    assert slb.override_basis("llm") == "llm_atr"
    assert slb.override_basis("floor") == "floor"  # 구 통합 kind — 하위호환 유지
    assert slb.override_basis("unknown") == ""


def test_override_basis_floor_split_labels():
    """L-E: 'floor' 이중 스탬퍼 라벨 분리 — 두 메커니즘이 구분되는 라벨을 낸다."""
    entry_floor = slb.override_basis("entry_floor")
    stop_floor = slb.override_basis("stop_floor")
    assert entry_floor == "entry_floor"        # scan 시점 entry_distance_floor
    assert stop_floor == "stop_floor"          # executor 시점 apply_stop_floor
    assert entry_floor != stop_floor           # 귀속 입도 분리(구 "floor" 붕괴 해소)
    # 구 통합 라벨은 하위호환 인식용으로 여전히 유효(구 저장 데이터의 "floor" 는 유효 코호트 키).
    assert slb.FLOOR_OVERRIDE_BASIS == "floor"


def test_override_basis_disabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_SL_BASIS_ENABLED", "0")
    assert slb.override_basis("llm") == ""
    assert slb.override_basis("floor") == ""


def _sig(engine="WyckoffSpring", sl_basis="combined:swing+atr"):
    from trade.strategy.engines.trend_pullback import TradeSignal
    return TradeSignal(symbol="BTCUSDT", side="long", entry_price=70000.0,
                       stop_loss=69000.0, take_profit_1=72000.0, take_profit_2=73000.0,
                       reason="x", engine_name=engine, sl_basis=sl_basis)


def test_llm_helper_restamps_llm_atr(monkeypatch):
    """LLM 진입파라미터 적용 → sl_basis = llm_atr (persona/native 덮어씀)."""
    import bot
    import dataclasses
    sig = _sig(sl_basis="persona_atr")
    routed = dataclasses.replace(sig, stop_loss=68800.0)
    monkeypatch.setattr(
        "engine.learn.ai_native.entry_parameter_policy.apply_llm_entry_parameters",
        lambda s, snap, mode=None: (routed, {"applied": True, "ts": "t", "confidence": 0.9}))
    out = bot._apply_llm_entry_parameters_to_signal(sig, snapshot=None, settings=None)
    assert out.sl_basis == "llm_atr"


def test_llm_helper_no_restamp_when_skipped(monkeypatch):
    """LLM 미적용 → 기존 sl_basis 유지."""
    import bot
    sig = _sig(sl_basis="persona_atr")
    monkeypatch.setattr(
        "engine.learn.ai_native.entry_parameter_policy.apply_llm_entry_parameters",
        lambda s, snap, mode=None: (sig, {"applied": False, "reason": "disabled"}))
    out = bot._apply_llm_entry_parameters_to_signal(sig, snapshot=None, settings=None)
    assert out.sl_basis == "persona_atr"


def test_floor_helper_restamps_floor_only_when_sl_floored(monkeypatch):
    """거리플로어가 SL 을 클램프(sl_floor flag) → sl_basis = entry_floor (L-E 분리)."""
    import bot
    import dataclasses
    sig = _sig(sl_basis="atr")
    routed = dataclasses.replace(sig, stop_loss=69500.0)
    monkeypatch.setattr(
        "trade.execute.entry_distance_floor.enforce_entry_distance_floor",
        lambda s, settings=None: (routed, {"applied": True, "flags": ["sl_floor"],
                                           "new_levels": {"stop_loss": 69500.0}}))
    out = bot._apply_entry_distance_floor_to_signal(sig, settings=None)
    assert out.sl_basis == "entry_floor"


def test_floor_helper_no_restamp_for_tp_only(monkeypatch):
    """TP-only 플로어(sl_floor 없음) → SL basis 불변."""
    import bot
    import dataclasses
    sig = _sig(sl_basis="atr")
    routed = dataclasses.replace(sig, take_profit_1=72500.0)
    monkeypatch.setattr(
        "trade.execute.entry_distance_floor.enforce_entry_distance_floor",
        lambda s, settings=None: (routed, {"applied": True, "flags": ["tp1_floor"],
                                           "new_levels": {"tp1": 72500.0}}))
    out = bot._apply_entry_distance_floor_to_signal(sig, settings=None)
    assert out.sl_basis == "atr"


# ─── executor 내부 stop_floor 재스탬프 (default ON, 최종 last writer) ────────

def test_stop_floor_restamps_sl_basis_when_fired(monkeypatch):
    """apply_stop_floor 가 SL 을 넓히면 sl_basis = stop_floor (L-E 분리, stale 라벨 방지)."""
    monkeypatch.setenv("CRYPTO_SL_BASIS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_PCT", "0.01")  # 1% 플로어 → 0.3% 스탑 강제 확장
    from trade.levels.stops import apply_stop_floor
    sig = _sig(sl_basis="persona_atr")  # entry 70000, sl 69000 → 1.43% (>1% 라 미발화)
    import dataclasses
    tight = dataclasses.replace(sig, stop_loss=69790.0)  # 0.3% → 1% 플로어 발화
    floored, detail = apply_stop_floor(tight, atr=None)
    assert detail is not None and floored is not tight
    assert floored.sl_basis == "stop_floor"
    # 스탑이 실제로 넓어졌는지 (order 흐름 정합)
    assert abs(70000.0 - floored.stop_loss) > abs(70000.0 - 69790.0)


def test_stop_floor_noop_keeps_label(monkeypatch):
    """스탑이 이미 충분히 넓으면 no-op → 라벨/스탑 불변."""
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_STOP_FLOOR_PCT", "0.0035")
    from trade.levels.stops import apply_stop_floor
    sig = _sig(sl_basis="persona_atr")  # 1.43% > 0.35% → no-op
    floored, detail = apply_stop_floor(sig, atr=None)
    assert detail is None and floored is sig
    assert floored.sl_basis == "persona_atr"
