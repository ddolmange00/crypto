import pytest

from config.settings import BINANCE_VIRTUAL_MODE, ConfigurationError, Settings, load_settings


def test_load_settings_defaults_to_paper(monkeypatch):
    # 2026-07-19: testnet 은퇴(binance_virtual 동작 불가) 반영 — bare load_settings() default = paper
    # (paper-shadow @ mainnet 섀도우 기본 러너). binance_virtual 은 명시 opt-in 만.
    monkeypatch.delenv("BOT_MODE", raising=False)
    # IMP-073: trading_modes preset 격리 — 모드 설정 시 17개 변수 자동 주입되므로
    # "no mode 환경에서의 코드 default" 를 검증하려면 mode + 주입 키들 모두 unset.
    monkeypatch.delenv("CRYPTO_TRADING_MODE", raising=False)
    for k in ("MAX_LEVERAGE", "DEFAULT_LEVERAGE", "MAX_RISK_PER_TRADE_PCT",
              "MAX_OPEN_POSITIONS", "MAX_DAILY_LOSS_PCT", "MAX_CONSECUTIVE_LOSSES",
              "CRYPTO_MAX_PORTFOLIO_HEAT"):
        monkeypatch.delenv(k, raising=False)

    settings = load_settings()

    assert settings.mode == "paper"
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


# ─────────────────────────────────────────────────────────────────────────────
# TP1 부분익절 비율 검증: (0, 1) 개구간 + finite. >=1.0 은 runner 파괴,
# NaN/Inf 는 미정의 close qty. (D6 guard 가 소비지점에서 이미 clamp 하지만,
# config-load fail-fast 가 위생상 우선.)
# ─────────────────────────────────────────────────────────────────────────────


def test_tp1_qty_pct_defaults_pass():
    """기본값 0.50 / 0.33 은 통과."""
    s = Settings().validate()
    assert s.scalp_tp1_qty_pct == 0.50
    assert s.swing_tp1_qty_pct == 0.33


def test_scalp_tp1_qty_pct_rejects_ge_one():
    """>=1.0 은 전량청산 masquerade — runner 파괴 → 거부."""
    with pytest.raises(ConfigurationError, match="scalp_tp1_qty_pct must be in"):
        Settings(scalp_tp1_qty_pct=1.5).validate()
    with pytest.raises(ConfigurationError, match="scalp_tp1_qty_pct must be in"):
        Settings(scalp_tp1_qty_pct=1.0).validate()


def test_scalp_tp1_qty_pct_rejects_zero_and_negative():
    with pytest.raises(ConfigurationError, match="scalp_tp1_qty_pct must be in"):
        Settings(scalp_tp1_qty_pct=0).validate()
    with pytest.raises(ConfigurationError, match="scalp_tp1_qty_pct must be in"):
        Settings(scalp_tp1_qty_pct=-0.1).validate()


def test_scalp_tp1_qty_pct_rejects_nan_and_inf():
    with pytest.raises(ConfigurationError, match="scalp_tp1_qty_pct must be in"):
        Settings(scalp_tp1_qty_pct=float("nan")).validate()
    with pytest.raises(ConfigurationError, match="scalp_tp1_qty_pct must be in"):
        Settings(scalp_tp1_qty_pct=float("inf")).validate()


def test_swing_tp1_qty_pct_rejects_out_of_range_and_nonfinite():
    for bad in (1.5, 1.0, 0, -0.1, float("nan"), float("inf")):
        with pytest.raises(ConfigurationError, match="swing_tp1_qty_pct must be in"):
            Settings(swing_tp1_qty_pct=bad).validate()


def test_tp1_qty_pct_accepts_valid_fractions():
    """0.50 / 0.33 명시 주입도 통과."""
    s = Settings(scalp_tp1_qty_pct=0.50, swing_tp1_qty_pct=0.33).validate()
    assert s.scalp_tp1_qty_pct == 0.50
    assert s.swing_tp1_qty_pct == 0.33


def test_liq_gate_buffer_mult_rejects_non_finite():
    """REFUTE S3: inf>=1.0 은 True 라 통과하던 구멍 → finite 명시 거부."""
    for bad in (float("inf"), float("nan"), 0.9):
        with pytest.raises(ConfigurationError, match="liq_gate_buffer_mult"):
            Settings(liq_gate_buffer_mult=bad).validate()


def test_liq_gate_mmr_boundary_rejects():
    """deep-review 2차 G⑥: mmr 경계 — 0.5(상한 개구간)·음수 reject. (NaN/inf 는 범위검사
    `0<=x<0.5` 관용구가 자동 거부.)"""
    for bad in (0.5, 0.6, -0.001, float("nan"), float("inf")):
        with pytest.raises(ConfigurationError, match="liq_gate_mmr"):
            Settings(liq_gate_mmr=bad).validate()


def test_liq_gate_env_roundtrip(monkeypatch):
    """deep-review 2차 G⑥: env 2키 → load_settings 반영 왕복."""
    monkeypatch.setenv("CRYPTO_LIQ_GATE_MMR", "0.004")
    monkeypatch.setenv("CRYPTO_LIQ_GATE_BUFFER_MULT", "2.0")
    s = load_settings()
    assert s.liq_gate_mmr == 0.004
    assert s.liq_gate_buffer_mult == 2.0


def test_liq_gate_mmr_by_symbol_defaults_and_env(monkeypatch):
    """P2 실측: 기본 dict(BTC 0.004·ETH 0.005·SOL 0.010·XRP 0.006) + JSON env override 왕복."""
    monkeypatch.delenv("CRYPTO_LIQ_GATE_MMR_BY_SYMBOL", raising=False)
    monkeypatch.delenv("CRYPTO_LIQ_GATE_MMR", raising=False)
    s = load_settings()
    assert s.liq_gate_mmr_by_symbol == {
        "BTCUSDT": 0.004, "ETHUSDT": 0.005, "SOLUSDT": 0.010, "XRPUSDT": 0.006,
    }
    assert s.liq_gate_mmr == 0.01  # 미지 심볼 보수 폴백(SOL 실측 0.010 > 구 prior 0.0065)
    monkeypatch.setenv("CRYPTO_LIQ_GATE_MMR_BY_SYMBOL", '{"BTCUSDT":0.005,"SOLUSDT":0.012}')
    s2 = load_settings()
    assert s2.liq_gate_mmr_by_symbol == {"BTCUSDT": 0.005, "SOLUSDT": 0.012}


def test_liq_gate_mmr_by_symbol_validate_rejects_bad_values():
    """P2: dict 값 validate — [0, 0.5) 밖·비유한·비수치·비dict reject."""
    for bad in (0.5, -0.001, float("nan"), float("inf")):
        with pytest.raises(ConfigurationError, match="liq_gate_mmr_by_symbol"):
            Settings(liq_gate_mmr_by_symbol={"BTCUSDT": bad}).validate()
    with pytest.raises(ConfigurationError, match="must be numeric"):
        Settings(liq_gate_mmr_by_symbol={"BTCUSDT": "abc"}).validate()
    with pytest.raises(ConfigurationError, match="must be a dict"):
        Settings(liq_gate_mmr_by_symbol=None).validate()


def test_liq_gate_mmr_by_symbol_coerces_str_to_float():
    """C5: str "0.004" 값은 validate 통과 후 **float 로 저장**(런타임 산술 TypeError 방지)."""
    s = Settings(liq_gate_mmr_by_symbol={"BTCUSDT": "0.004", "ETHUSDT": 0.005}).validate()
    assert s.liq_gate_mmr_by_symbol == {"BTCUSDT": 0.004, "ETHUSDT": 0.005}
    assert all(isinstance(v, float) for v in s.liq_gate_mmr_by_symbol.values())


def test_liq_gate_mmr_by_symbol_env_bad_value_fails_loud(monkeypatch):
    """C5: JSON env 오형식 값(비수치)은 bare ValueError 아닌 ConfigurationError(fail-loud)."""
    monkeypatch.setenv("CRYPTO_LIQ_GATE_MMR_BY_SYMBOL", '{"SOLUSDT":"abc"}')
    with pytest.raises(ConfigurationError, match="must be numeric"):
        load_settings()
