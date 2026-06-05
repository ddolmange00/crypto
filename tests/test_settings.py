import pytest

from config.settings import BINANCE_VIRTUAL_MODE, ConfigurationError, Settings, load_settings


def test_load_settings_defaults_to_binance_virtual(monkeypatch):
    monkeypatch.delenv("BOT_MODE", raising=False)
    # IMP-073: trading_modes preset 격리 — 모드 설정 시 17개 변수 자동 주입되므로
    # "no mode 환경에서의 코드 default" 를 검증하려면 mode + 주입 키들 모두 unset.
    monkeypatch.delenv("CRYPTO_TRADING_MODE", raising=False)
    for k in ("MAX_LEVERAGE", "DEFAULT_LEVERAGE", "MAX_RISK_PER_TRADE_PCT",
              "MAX_OPEN_POSITIONS", "MAX_DAILY_LOSS_PCT", "MAX_CONSECUTIVE_LOSSES",
              "CRYPTO_MAX_PORTFOLIO_HEAT"):
        monkeypatch.delenv(k, raising=False)

    settings = load_settings()

    assert settings.mode == "binance_virtual"
    # 고정밀 차등 매매 (2026-05-16): 시그널 등급별 차등. max는 절대 상한.
    assert settings.max_leverage == 10
    assert settings.default_leverage == 3
    assert settings.max_risk_per_trade_pct == 0.015


def test_live_mode_is_rejected():
    with pytest.raises(RuntimeError, match="Live trading is blocked"):
        Settings(mode="live").validate()


def test_binance_virtual_mode_is_allowed_after_user_approval():
    settings = Settings(mode=BINANCE_VIRTUAL_MODE).validate()

    assert settings.mode == BINANCE_VIRTUAL_MODE
    assert settings.binance_virtual_base_url == "https://demo-fapi.binance.com"


def test_mainnet_binance_url_is_rejected():
    with pytest.raises(ConfigurationError, match="approved testnet"):
        Settings(
            mode=BINANCE_VIRTUAL_MODE,
            binance_virtual_base_url="https://fapi.binance.com",
        ).validate()


def test_telegram_api_base_url_must_use_https():
    with pytest.raises(ConfigurationError, match="Telegram API"):
        Settings(telegram_api_base_url="http://api.telegram.org").validate()


def test_leverage_cap_cannot_exceed_10x():
    """고정밀 차등 매매: 절대 상한 10x (스캘프 A+ BTC만). paper/binance_virtual 전용."""
    with pytest.raises(ConfigurationError, match="must not exceed 10x"):
        Settings(max_leverage=11).validate()


def test_max_risk_per_trade_must_be_positive():
    with pytest.raises(ConfigurationError, match="Max risk per trade"):
        Settings(max_risk_per_trade_pct=0).validate()


# ─────────────────────────────────────────────────────────────────────────────
# IMP-035: 시간대 기반 진입 차단 옵션 테스트
# ─────────────────────────────────────────────────────────────────────────────


def test_imp035_entry_block_default_disabled():
    """default OFF — 신규 옵션은 기존 동작 보호."""
    s = Settings().validate()
    assert s.entry_block_utc_hour_start is None
    assert s.entry_block_utc_hour_end is None


def test_imp035_entry_block_valid_range():
    """유효 범위 (0~23) 통과."""
    s = Settings(entry_block_utc_hour_start=18, entry_block_utc_hour_end=21).validate()
    assert s.entry_block_utc_hour_start == 18
    assert s.entry_block_utc_hour_end == 21


def test_imp035_entry_block_partial_set_rejected():
    """한쪽만 설정하면 거부 (의도 명확화)."""
    with pytest.raises(ConfigurationError, match="both be set or both None"):
        Settings(entry_block_utc_hour_start=18).validate()
    with pytest.raises(ConfigurationError, match="both be set or both None"):
        Settings(entry_block_utc_hour_end=21).validate()


def test_imp035_entry_block_out_of_range_rejected():
    """0~23 범위 벗어나면 거부."""
    with pytest.raises(ConfigurationError, match="must be in 0~23"):
        Settings(entry_block_utc_hour_start=24, entry_block_utc_hour_end=25).validate()
    with pytest.raises(ConfigurationError, match="must be in 0~23"):
        Settings(entry_block_utc_hour_start=-1, entry_block_utc_hour_end=5).validate()


def test_imp035_entry_block_start_must_be_le_end():
    """start > end 거부."""
    with pytest.raises(ConfigurationError, match="must be <= end"):
        Settings(entry_block_utc_hour_start=21, entry_block_utc_hour_end=18).validate()


# ─────────────────────────────────────────────────────────────────────────────
# IMP-036: 심볼별 프리셋 매핑 테스트
# ─────────────────────────────────────────────────────────────────────────────


def test_imp036_preset_per_symbol_default_none():
    """default None — 기존 active_preset 동작 보호."""
    s = Settings().validate()
    assert s.preset_per_symbol is None


def test_imp036_preset_per_symbol_valid_dict():
    """유효한 프리셋 매핑 통과."""
    s = Settings(preset_per_symbol={"BTCUSDT": "TRIPLE_CROWN", "ETHUSDT": "ETH_CROWN"}).validate()
    assert s.preset_per_symbol == {"BTCUSDT": "TRIPLE_CROWN", "ETHUSDT": "ETH_CROWN"}


def test_imp036_preset_per_symbol_unknown_preset_rejected():
    """존재하지 않는 프리셋 이름 거부."""
    with pytest.raises(ConfigurationError, match="unknown preset"):
        Settings(preset_per_symbol={"BTCUSDT": "NONEXISTENT_PRESET"}).validate()


def test_imp036_preset_per_symbol_invalid_type_rejected():
    """dict 아닌 타입 거부."""
    with pytest.raises(ConfigurationError, match="must be a dict"):
        Settings(preset_per_symbol="not a dict").validate()


def test_imp036_preset_per_symbol_non_string_value_rejected():
    """값이 문자열 아니면 거부."""
    with pytest.raises(ConfigurationError, match="must be strings"):
        Settings(preset_per_symbol={"BTCUSDT": 123}).validate()


# ─────────────────────────────────────────────────────────────────────────────
# IMP-039: 심볼별 risk multiplier 테스트
# ─────────────────────────────────────────────────────────────────────────────


def test_imp039_symbol_risk_multiplier_default_none():
    s = Settings().validate()
    assert s.symbol_risk_multiplier is None


def test_imp039_symbol_risk_multiplier_valid():
    s = Settings(symbol_risk_multiplier={"SOLUSDT": 0.5}).validate()
    assert s.symbol_risk_multiplier == {"SOLUSDT": 0.5}


def test_imp039_symbol_risk_multiplier_out_of_range_rejected():
    with pytest.raises(ConfigurationError, match="must be in"):
        Settings(symbol_risk_multiplier={"SOLUSDT": 1.5}).validate()
    with pytest.raises(ConfigurationError, match="must be in"):
        Settings(symbol_risk_multiplier={"SOLUSDT": 0}).validate()
    with pytest.raises(ConfigurationError, match="must be in"):
        Settings(symbol_risk_multiplier={"SOLUSDT": -0.5}).validate()


def test_imp039_symbol_risk_multiplier_non_numeric_rejected():
    with pytest.raises(ConfigurationError, match="must be numeric"):
        Settings(symbol_risk_multiplier={"SOLUSDT": "half"}).validate()


def test_imp039_symbol_risk_multiplier_invalid_type_rejected():
    with pytest.raises(ConfigurationError, match="must be a dict"):
        Settings(symbol_risk_multiplier="not a dict").validate()
