"""IMP-055: tiered_micro_scorer + tier_classifier 단위 테스트."""
from __future__ import annotations

import pytest

from engine.decide.signal.tier_classifier import classify_symbol_tier, TIER_BTC, TIER_MAJOR_ALT, TIER_SMALL_ALT
from engine.decide.signal.tiered_micro_scorer import score_micro_by_tier, check_micro_hard_block


# ── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _micro(
    net_side: str = "neutral",
    net_strength: float = 0.0,
    obi_side: str = "neutral",
    obi_str: float = 0.0,
    tfi_side: str = "neutral",
    tfi_str: float = 0.0,
    funding_side: str = "neutral",
    funding_str: float = 0.0,
    is_cliff: bool = False,
    is_extreme: bool = False,
    lsr_side: str = "neutral",
    lsr_str: float = 0.0,
) -> dict:
    return {
        "net_side": net_side,
        "net_strength": net_strength,
        "obi": {"signal_side": obi_side, "strength": obi_str},
        "tfi": {"signal_side": tfi_side, "strength": tfi_str},
        "funding": {
            "signal_side": funding_side,
            "strength": funding_str,
            "is_cliff": is_cliff,
            "is_extreme": is_extreme,
        },
        "long_short_ratio": {"signal_side": lsr_side, "strength": lsr_str},
    }


# ── tier_classifier ───────────────────────────────────────────────────────────

class TestTierClassifier:

    def test_btc_tier(self):
        assert classify_symbol_tier("BTCUSDT") == TIER_BTC

    def test_major_alt_eth(self):
        assert classify_symbol_tier("ETHUSDT") == TIER_MAJOR_ALT

    def test_major_alt_sol(self):
        assert classify_symbol_tier("SOLUSDT") == TIER_MAJOR_ALT

    def test_major_alt_xrp(self):
        assert classify_symbol_tier("XRPUSDT") == TIER_MAJOR_ALT

    def test_major_alt_bnb(self):
        assert classify_symbol_tier("BNBUSDT") == TIER_MAJOR_ALT

    def test_small_alt_doge(self):
        assert classify_symbol_tier("DOGEUSDT") == TIER_SMALL_ALT

    def test_case_insensitive(self):
        assert classify_symbol_tier("btcusdt") == TIER_BTC
        assert classify_symbol_tier("ethusdt") == TIER_MAJOR_ALT


# ── score_micro_by_tier ───────────────────────────────────────────────────────

class TestScoreMicroByTier:

    def test_neutral_returns_zero(self):
        m = _micro()
        delta, reason, side = score_micro_by_tier(m, TIER_BTC)
        assert delta == 0
        assert reason == ""

    def test_btc_long_net_strength_full(self):
        """BTC net=long, strength=1.0 → delta = base_max(6)."""
        m = _micro(net_side="long", net_strength=1.0)
        delta, _, _ = score_micro_by_tier(m, TIER_BTC)
        assert delta == 6

    def test_btc_short_net_strength_full(self):
        """BTC net=short, strength=1.0 → delta = -6."""
        m = _micro(net_side="short", net_strength=1.0)
        delta, _, _ = score_micro_by_tier(m, TIER_BTC)
        assert delta == -6

    def test_btc_obi_tfi_confluence_boost(self):
        """BTC OBI+TFI 동일 long → base + boost (최대 ±10)."""
        m = _micro(
            net_side="long", net_strength=1.0,
            obi_side="long", obi_str=1.0,
            tfi_side="long", tfi_str=1.0,
        )
        delta, reason, _ = score_micro_by_tier(m, TIER_BTC)
        assert delta == 10  # 6(base) + 4(boost)
        assert "OBI/TFI" in reason

    def test_major_alt_lower_cap(self):
        """Major-alt net=long strength=1.0 → base_max=5 (BTC보다 낮음)."""
        m = _micro(net_side="long", net_strength=1.0)
        delta_btc, _, _ = score_micro_by_tier(m, TIER_BTC)
        delta_major, _, _ = score_micro_by_tier(m, TIER_MAJOR_ALT)
        assert delta_major < delta_btc
        assert delta_major == 5

    def test_small_alt_lowest_cap(self):
        """Small-alt net=long strength=1.0 → base_max=4."""
        m = _micro(net_side="long", net_strength=1.0)
        delta, _, _ = score_micro_by_tier(m, TIER_SMALL_ALT)
        assert delta == 4

    def test_small_alt_non_extreme_funding_ignored(self):
        """Small-alt: is_extreme=False 펀딩은 net 기여에서 제외."""
        # 펀딩이 net_strength에 반영돼 있어도 extreme 아니면 small-alt scoring에서 펀딩 감쇠
        # → 별도 funding_weight=0.5 적용 (net_strength 은 조정 불가 — fetch_all 기반)
        # 이 테스트는 funding_weight 적용 후에도 score가 낮음을 확인
        m = _micro(net_side="long", net_strength=0.5,
                   funding_side="long", funding_str=1.0, is_extreme=False)
        delta, _, _ = score_micro_by_tier(m, TIER_SMALL_ALT)
        assert delta == 2  # round(0.5 * 4) = 2

    def test_none_micro_returns_zero(self):
        delta, reason, side = score_micro_by_tier(None, TIER_BTC)  # type: ignore[arg-type]
        assert delta == 0

    def test_reason_contains_tier(self):
        m = _micro(net_side="long", net_strength=0.5)
        _, reason, _ = score_micro_by_tier(m, TIER_MAJOR_ALT)
        assert "major_alt" in reason


# ── check_micro_hard_block ────────────────────────────────────────────────────

class TestCheckMicroHardBlock:

    def test_btc_obi_hard_block_long(self, monkeypatch):
        """BTC OBI short≥0.6 일 때 long 진입 → 차단."""
        monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1")
        m = _micro(obi_side="short", obi_str=0.65)
        assert check_micro_hard_block(m, TIER_BTC, "long") is True

    def test_btc_obi_below_thresh_no_block(self, monkeypatch):
        """BTC OBI short=0.5 (< relaxed thresh) → 차단 안 됨."""
        monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1")
        m = _micro(obi_side="short", obi_str=0.5)
        assert check_micro_hard_block(m, TIER_BTC, "long") is False

    def test_btc_same_direction_no_block(self, monkeypatch):
        """BTC OBI long — long 진입 → 차단 안 됨."""
        monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1")
        m = _micro(obi_side="long", obi_str=0.9)
        assert check_micro_hard_block(m, TIER_BTC, "long") is False

    def test_major_alt_obi_alone_no_block(self, monkeypatch):
        """Major-alt OBI 단독 역방향 (TFI 중립) → 차단 안 됨."""
        monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1")
        m = _micro(obi_side="short", obi_str=0.9, tfi_side="neutral", tfi_str=0.0)
        assert check_micro_hard_block(m, TIER_MAJOR_ALT, "long") is False

    def test_major_alt_obi_tfi_both_block(self, monkeypatch):
        """Major-alt OBI+TFI 둘 다 역방향 → 차단."""
        monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1")
        m = _micro(obi_side="short", obi_str=0.65, tfi_side="short", tfi_str=0.5)
        assert check_micro_hard_block(m, TIER_MAJOR_ALT, "long") is True

    def test_small_alt_obi_only_no_block(self, monkeypatch):
        """Small-alt OBI 역방향만 → 차단 안 됨 (스푸핑 위험)."""
        monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1")
        m = _micro(obi_side="short", obi_str=0.9)
        assert check_micro_hard_block(m, TIER_SMALL_ALT, "long") is False

    def test_small_alt_extreme_funding_plus_lsr_block(self, monkeypatch):
        """Small-alt 극단 펀딩 short + LSR short → long 차단."""
        monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1")
        m = _micro(
            funding_side="short", funding_str=1.0, is_extreme=True,
            lsr_side="short", lsr_str=0.5,
        )
        assert check_micro_hard_block(m, TIER_SMALL_ALT, "long") is True

    def test_small_alt_extreme_funding_no_lsr_no_block(self, monkeypatch):
        """Small-alt 극단 펀딩 short + LSR 중립 → 차단 안 됨."""
        monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1")
        m = _micro(
            funding_side="short", funding_str=1.0, is_extreme=True,
            lsr_side="neutral", lsr_str=0.0,
        )
        assert check_micro_hard_block(m, TIER_SMALL_ALT, "long") is False

    def test_disabled_never_blocks(self, monkeypatch):
        """CRYPTO_MICROSTRUCTURE_ENABLED=0 → 하드블록 비활성."""
        monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "0")
        m = _micro(obi_side="short", obi_str=1.0)
        assert check_micro_hard_block(m, TIER_BTC, "long") is False

    def test_short_entry_btc_hard_block(self, monkeypatch):
        """BTC OBI long≥0.4 → short 진입 차단."""
        monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1")
        m = _micro(obi_side="long", obi_str=0.65)
        assert check_micro_hard_block(m, TIER_BTC, "short") is True

    def test_env_can_override_btc_micro_hard_block_threshold(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_MICRO_HARD_BLOCK_BTC_OBI", "0.45")
        m = _micro(obi_side="short", obi_str=0.5)
        assert check_micro_hard_block(m, TIER_BTC, "long") is True
