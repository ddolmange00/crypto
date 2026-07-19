"""config.settings 안전 스모크 회귀 테스트.

원래 CRYPTOBOT 전체(엔진/CLI/broker) 스모크였으나 V2 트리 purge(2026-07-20 `5dbc104`)로
V2 모듈 import 스모크 8종은 은퇴하고, 살아있는 config.settings 안전 기본값 검증 4종만 보존한다:
settings 로드 가능 + 실거래 모드 차단(L4 절대금지) + max_leverage 상한 + 허용 모드 검증.

원칙: import + lightweight call 만 (heavy 백테스트/네트워크 호출 X), 각 테스트 1초 이내.
"""
from __future__ import annotations

import pytest


def test_smoke_import_settings():
    """config/settings 로드."""
    from config.settings import load_settings, Settings, ConfigurationError
    assert callable(load_settings)
    assert Settings is not None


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
