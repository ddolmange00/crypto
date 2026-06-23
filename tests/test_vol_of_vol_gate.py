"""AB-0028 / IMP-377 §3 — vol-of-vol 진입 동결 게이트 테스트.

R9(2026-06-23): observe 중간상태 제거 — on/off live(default ON=freeze).
⚠️ conftest autouse `_disable_vol_of_vol_freeze_in_tests` 가 ENABLED=0 으로 격리하므로,
live 거동 검증 테스트는 명시적으로 setenv("CRYPTO_VOL_OF_VOL_FREEZE_ENABLED","1") 한다.
"""
from __future__ import annotations

from types import SimpleNamespace

from engine.decide.signal.vol_of_vol_gate import evaluate_freeze, vol_of_vol_freeze_enabled

_HI = SimpleNamespace(vol_of_vol_high=True)
_LO = SimpleNamespace(vol_of_vol_high=False)


class TestEnabled:
    def test_default_enabled(self, monkeypatch):
        monkeypatch.delenv("CRYPTO_VOL_OF_VOL_FREEZE_ENABLED", raising=False)
        assert vol_of_vol_freeze_enabled() is True

    def test_off_flag(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_OF_VOL_FREEZE_ENABLED", "0")
        assert vol_of_vol_freeze_enabled() is False


class TestFreezeDecision:
    def test_off_never_freezes(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_OF_VOL_FREEZE_ENABLED", "0")
        d = evaluate_freeze(_HI, "MomentumBurst")
        assert d.would_freeze is False
        assert d.should_block is False

    def test_on_blocks_breakout_in_transition(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_OF_VOL_FREEZE_ENABLED", "1")
        d = evaluate_freeze(_HI, "DonchianVolumeBreakout")
        assert d.would_freeze is True
        assert d.should_block is True

    def test_mean_reversion_exempt(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_OF_VOL_FREEZE_ENABLED", "1")
        d = evaluate_freeze(_HI, "CrowdedSqueeze")
        assert d.would_freeze is False
        assert d.reason == "exempt_engine"

    def test_normal_vov_no_freeze(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_OF_VOL_FREEZE_ENABLED", "1")
        d = evaluate_freeze(_LO, "MomentumBurst")
        assert d.would_freeze is False
        assert d.reason == "vov_normal"

    def test_custom_engine_set(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_OF_VOL_FREEZE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_VOL_OF_VOL_FREEZE_ENGINES", "FooEngine,BarEngine")
        assert evaluate_freeze(_HI, "FooEngine").should_block is True
        assert evaluate_freeze(_HI, "MomentumBurst").would_freeze is False  # 더이상 기본set 아님

    def test_missing_attr_safe(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_OF_VOL_FREEZE_ENABLED", "1")
        d = evaluate_freeze(SimpleNamespace(), "MomentumBurst")  # vol_of_vol_high 없음
        assert d.would_freeze is False


class TestSnapshotField:
    def test_snapshot_carries_vol_of_vol(self):
        from engine.observe.scanner.market_data import MarketSnapshot
        snap = MarketSnapshot(symbol="BTCUSDT", mark_price=1.0, funding_rate=0.0,
                              candles_15m=[], candles_1h=[])
        assert snap.vol_of_vol_high is False  # default
