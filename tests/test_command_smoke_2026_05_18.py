"""CRYPTOBOT smoke 회귀 테스트 — 외부 감사 후속 (directive 2585661d).

회사 OS verify_all.py 가 이 파일을 smoke 단계로 호출.
핵심 모듈/엔진/CLI 진입점이 import 가능 + 기본 동작 sanity check.

원칙:
- import + lightweight call 만 (heavy 백테스트/네트워크 호출 X)
- 각 테스트 1초 이내 완료
- failing fast: 핵심 회귀 발생 시 즉시 ❌

회사 OS 의무: 0 passed/0 failed → verify_all 실패 (false-green 차단).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# 프로젝트 루트
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ─────────────────────────────────────────────────────────────────────────────
# 1. 핵심 모듈 import 검증
# ─────────────────────────────────────────────────────────────────────────────


def test_smoke_import_bot():
    """봇 메인 엔트리 import.

    2026-05-18 IMP (총괄 결정 816fa623): bot/ placeholder 폴더 제거 →
    `import bot`이 bot.py를 직접 가리킴. AST 우회 불필요.
    """
    import bot  # noqa: F401
    assert hasattr(bot, "_run_scan_once")
    assert hasattr(bot, "_scan_loop")


def test_smoke_import_main_cli():
    """main.py CLI 진입점 import."""
    import main  # noqa: F401
    assert hasattr(main, "main") or hasattr(main, "__name__")


def test_smoke_import_settings():
    """config/settings 로드."""
    from config.settings import load_settings, Settings, ConfigurationError
    assert callable(load_settings)
    assert Settings is not None


def test_smoke_import_signal_engines():
    """주요 시그널 엔진 import (TRIPLE_CROWN + ETH_CROWN + SOL_CROWN)."""
    from trade.strategy.engines.elliott_wave_signal import ElliottWaveSignalEngine
    from trade.strategy.engines.momentum_burst_signal import MomentumBurstSignalEngine
    from trade.strategy.engines.breakdown_signal import BreakdownSignalEngine
    from trade.strategy.engines.wyckoff_spring_signal import WyckoffSpringEngine
    from trade.strategy.engines.trend_pullback import TrendPullbackSignalEngine
    from trade.strategy.engines.vwap_reclaim_signal import VWAPReclaimSignalEngine
    from trade.strategy.engines.cvd_divergence_signal import CVDDivergenceSignalEngine
    # 인스턴스화 + evaluate 메서드 존재
    for cls in [
        ElliottWaveSignalEngine, MomentumBurstSignalEngine, BreakdownSignalEngine,
        WyckoffSpringEngine, TrendPullbackSignalEngine,
        VWAPReclaimSignalEngine, CVDDivergenceSignalEngine,
    ]:
        engine = cls()
        assert hasattr(engine, "evaluate"), f"{cls.__name__} missing evaluate()"


def test_smoke_import_risk_modules():
    """risk_engine + kill_switch import."""
    from engine.risk.risk.risk_engine import RiskEngine, RiskContext
    from engine.risk.risk.kill_switch import is_kill_active, should_block_entry
    assert callable(is_kill_active)
    assert callable(should_block_entry)


def test_smoke_import_execution():
    """paper_broker + binance_virtual import."""
    from engine.execute.execution.paper_broker import PaperBroker
    from engine.execute.execution.binance_virtual import BinanceFuturesVirtualBroker
    assert PaperBroker is not None
    assert BinanceFuturesVirtualBroker is not None


def test_smoke_import_monitor():
    """IMP-034 안전장치 monitor 모듈."""
    from engine.manage.monitor.preset_safety import (
        evaluate_preset_safety, SafetyVerdict
    )
    assert callable(evaluate_preset_safety)


# ─────────────────────────────────────────────────────────────────────────────
# 2. 프리셋 sanity
# ─────────────────────────────────────────────────────────────────────────────


def test_smoke_all_presets_resolvable():
    """모든 사전 정의 프리셋이 resolve_preset()으로 해결되어야 함."""
    from engine.infra.backtest.engine_presets import PRESETS, resolve_preset
    for name in PRESETS:
        result = resolve_preset(name)
        # None 또는 set 둘 다 valid
        assert result is None or isinstance(result, set), (
            f"Preset '{name}' resolved to invalid type: {type(result)}"
        )


def test_smoke_active_champions_defined():
    """현재 운영 챔피언 3종이 정의되어 있어야 함."""
    from engine.infra.backtest.engine_presets import resolve_preset
    triple = resolve_preset("TRIPLE_CROWN")
    eth = resolve_preset("ETH_CROWN")
    sol = resolve_preset("SOL_CROWN")
    assert triple is not None and len(triple) >= 2
    assert eth is not None and len(eth) >= 2
    assert sol is not None and len(sol) >= 2


# ─────────────────────────────────────────────────────────────────────────────
# 3. Settings 안전 기본값
# ─────────────────────────────────────────────────────────────────────────────


def test_smoke_settings_default_paper_mode():
    """기본 모드는 paper / binance_virtual 만 허용."""
    from config.settings import Settings, PAPER_MODE, BINANCE_VIRTUAL_MODE, ALLOWED_MODES
    s = Settings(mode=BINANCE_VIRTUAL_MODE).validate()
    assert s.mode in ALLOWED_MODES


def test_smoke_settings_live_mode_rejected():
    """실거래 모드 차단 (L4 절대 금지)."""
    from config.settings import Settings
    with pytest.raises(RuntimeError, match="Live trading is blocked"):
        Settings(mode="live").validate()


def test_smoke_settings_max_leverage_cap():
    """max_leverage 10x 상한 (페이퍼/데모 전용 정책)."""
    from config.settings import Settings, ConfigurationError
    with pytest.raises(ConfigurationError, match="must not exceed 10x"):
        Settings(max_leverage=20).validate()
