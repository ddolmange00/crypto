"""tests/test_range_bundle_signal.py — W2-S6 R_range 레인지 fade 번들 엔진 + 5-SSOT 등재.

RangeBundle = fade family(8엔진) 복합 z-알파 1포지션. 개별 엔진 무변경(추가 논리엔진).
검증: ARM/KILL 게이트 · 복합 알파 부호(-sign(alpha)) · 펀딩 수취 틸트 · 좌표 부호 · 등재 계약(roster 56)
· 캔들부족/지표결측 fail-safe. gate 로직은 classify_trend_range/compute_vwap/wilder_atr 을 결정론
스텁으로 격리해 각 분기를 단독 검증(구성 8엔진은 fake stub 으로 side·strength 주입).

W2-S6 REFUTE accepted 보강: ① lifecycle 억제(shadow/정비)·taxonomy 플래그 OFF 구성엔진의 번들
표결 제외(운영자 on/off 존중) ② 신장 전제(entry 가 fade 방향 1σ 밴드 외곽) + RR1<1 퇴화 seed 차단
③ 독립성 보정(상관 votes 인플레 할인 alpha·√(N_eff/K)) ④ 등가중 4엔진 정확경계(|alpha|=2.0 발화)·
weight-floor(score=0 → 1표)·funding None 중립. corr lookup 은 zero-corr 로 격리(patched fixture)해
기존 발화 경로가 α 불변임을 보장, 고상관은 별도 pin 으로 축소 확인.
"""
from __future__ import annotations

import pytest

from engine.observe.analysis.vwap import VWAPValue
import trade.strategy.engines.range_bundle_signal as rb
from trade.strategy.engines.range_bundle_signal import RangeBundleSignalEngine
from trade.strategy.engines.trend_pullback import TradeSignal


# ── fixtures / helpers ───────────────────────────────────────────────────────
class _Candle:
    def __init__(self, close: float):
        self.open = close
        self.high = close
        self.low = close
        self.close = close
        self.volume = 1.0


class _Snap:
    def __init__(self, close: float = 100.0, funding_rate: float = 0.0, n: int = 40):
        self.symbol = "BTCUSDT"
        self.candles_15m = [_Candle(close) for _ in range(n)]
        self.funding_rate = funding_rate


class _FakeEngine:
    """side·analysis_score 를 주입하는 구성엔진 스텁(None=미발화)."""
    def __init__(self, side, score=60, name="Fake", raises=False):
        self._side = side
        self._score = score
        self._name = name
        self._raises = raises
        self.engine_name = name   # resolve_logical_name(_operator_disabled 표결 제외 판정)용 논리명

    def evaluate(self, snapshot):
        if self._raises:
            raise RuntimeError("boom")
        if self._side is None:
            return None
        return TradeSignal(
            symbol=snapshot.symbol, side=self._side, entry_price=100.0,
            stop_loss=99.0, take_profit_1=101.0, take_profit_2=102.0,
            reason="fake", analysis_score=self._score, engine_name=self._name,
        )


def _vwap(vwap=95.0, u1=98.0, l1=92.0, u2=101.0, l2=89.0, price=100.0):
    # 기본값 = short 발화 정합(entry=100 ≥ upper_1σ=98 신장 전제 통과 + reward1=5 ≥ risk=1.5 RR1≥1).
    # 구 기본값(vwap98/u1_99/u2_102)은 1σ 전제·RR1 게이트 신설로 미발화 → firing 픽스처 재정합.
    return VWAPValue(vwap=vwap, upper_1sigma=u1, lower_1sigma=l1,
                     upper_2sigma=u2, lower_2sigma=l2, current_price=price,
                     position="above_2σ")


@pytest.fixture
def patched(monkeypatch):
    """classify_trend_range / compute_vwap / wilder_atr / candle_values 결정론 격리 + zero-corr lookup.

    load_corr_lookup 을 무상관(ρ̄=0) 로 격리 → N_eff=K → α 불변(독립성 보정이 firing 경로를 바꾸지
    않게). 고상관 축소는 별도 테스트가 명시 patch.
    """
    state = {"tr": {"adx": 15.0, "hurst": 0.40, "er": 0.20}, "vwap": _vwap(), "atr": 1.0}
    monkeypatch.setattr(rb, "candle_values", lambda *a, **k: [])
    monkeypatch.setattr(rb, "classify_trend_range", lambda *a, **k: state["tr"])
    monkeypatch.setattr(rb, "compute_vwap", lambda *a, **k: state["vwap"])
    monkeypatch.setattr(rb, "wilder_atr", lambda *a, **k: state["atr"])
    monkeypatch.setattr(rb, "load_corr_lookup", lambda *a, **k: (lambda x, y: 0.0))
    return state


def _engine_with(sides, scores=None, raises_idx=None):
    eng = RangeBundleSignalEngine()
    scores = scores or [60] * len(sides)
    fakes = []
    for i, (s, sc) in enumerate(zip(sides, scores)):
        fakes.append(_FakeEngine(s, sc, name=f"E{i}", raises=(raises_idx == i)))
    eng._engines = tuple(fakes)
    return eng


# ── ARM / KILL 게이트 ────────────────────────────────────────────────────────
def test_arm_gate_blocks_non_range(patched):
    """ADX≥20(레인지 미확증) → 미발화 (5엔진 short 합의로도)."""
    patched["tr"] = {"adx": 22.0, "hurst": 0.40, "er": 0.20}
    eng = _engine_with(["short"] * 5)
    assert eng.evaluate(_Snap(close=100.0)) is None


def test_arm_gate_blocks_high_hurst(patched):
    patched["tr"] = {"adx": 15.0, "hurst": 0.50, "er": 0.20}   # hurst≥0.45
    eng = _engine_with(["short"] * 5)
    assert eng.evaluate(_Snap(close=100.0)) is None


def test_kill_circuit_breaker(patched):
    """ADX>25 또는 Hurst>0.55 → 미발화.

    ⚠️ false-comfort 주의: 진입 시점의 KILL 은 ARM 게이트(ADX<20 ∧ Hurst<0.45)에 **행동상
    포섭**된다 — ADX>25/Hurst>0.55 면 ARM 도 이미 미발화(이 pin 이 통과해도 KILL 분기의 *독립*
    진입차단을 증명하진 않는다). KILL 분기의 실효 = range_kill 임계 문서화 + 관리층(청산) 인계
    지점(보유 청산은 관리층 소관, 이 슬라이스 밖)."""
    patched["tr"] = {"adx": 26.0, "hurst": 0.40, "er": 0.20}
    assert _engine_with(["short"] * 5).evaluate(_Snap()) is None
    patched["tr"] = {"adx": 15.0, "hurst": 0.60, "er": 0.20}
    assert _engine_with(["short"] * 5).evaluate(_Snap()) is None


def test_er_tertiary_blocks_but_fail_open_when_none(patched):
    """ER≥0.30 → 차단. ER None → 2조건 축소(fail-open)로 발화."""
    patched["tr"] = {"adx": 15.0, "hurst": 0.40, "er": 0.35}
    assert _engine_with(["short"] * 5).evaluate(_Snap()) is None
    patched["tr"] = {"adx": 15.0, "hurst": 0.40, "er": None}
    sig = _engine_with(["short"] * 5).evaluate(_Snap(close=100.0))
    assert sig is not None and sig.side == "short"


def test_missing_primary_axis_failsafe(patched):
    """ADX 또는 Hurst 미산출(None) = 국면 미상 → 미발화."""
    patched["tr"] = {"adx": None, "hurst": 0.40, "er": 0.20}
    assert _engine_with(["short"] * 5).evaluate(_Snap()) is None
    patched["tr"] = {"adx": 15.0, "hurst": None, "er": 0.20}
    assert _engine_with(["short"] * 5).evaluate(_Snap()) is None
    # classify_trend_range 자체가 None
    patched["tr"] = None
    assert _engine_with(["short"] * 5).evaluate(_Snap()) is None


# ── 복합 알파 부호 (-sign(alpha)) ────────────────────────────────────────────
def test_alpha_sign_short_when_engines_fade_up(patched):
    """구성엔진 다수 short(위로 과신장 fade) → alpha>0 → -sign = short."""
    sig = _engine_with(["short"] * 5).evaluate(_Snap(close=100.0))
    assert sig is not None and sig.side == "short"


def test_alpha_sign_long_when_engines_fade_down(patched):
    """구성엔진 다수 long(아래로 과신장 fade) → alpha<0 → -sign = long. 가격을 하단 1σ 밖으로 세팅
    (entry=100 ≤ lower_1σ=101 신장 전제 통과 + reward1=4 ≥ risk=2.5 RR1≥1)."""
    patched["vwap"] = _vwap(vwap=104.0, u1=107.0, l1=101.0, u2=110.0, l2=98.0, price=100.0)
    sig = _engine_with(["long"] * 5).evaluate(_Snap(close=100.0))
    assert sig is not None and sig.side == "long"


def test_below_threshold_no_fire(patched):
    """2엔진만 합의 → |alpha|≈1.41 < 2.0 → 미발화."""
    assert _engine_with(["short", "short"]).evaluate(_Snap()) is None


def test_conflicting_engines_cancel_no_fire(patched):
    """동수 long/short 상쇄 → alpha≈0 → 미발화."""
    assert _engine_with(["short", "short", "long", "long"]).evaluate(_Snap()) is None


def test_no_sub_engine_fires_no_signal(patched):
    assert _engine_with([None] * 8).evaluate(_Snap()) is None


# ── 좌표 부호 ────────────────────────────────────────────────────────────────
def test_coordinate_signs_short(patched):
    """short: TP2 ≤ TP1 < entry < SL, TP1=VWAP 중앙."""
    sig = _engine_with(["short"] * 5).evaluate(_Snap(close=100.0))
    assert sig is not None
    assert sig.take_profit_2 <= sig.take_profit_1 < sig.entry_price < sig.stop_loss
    assert sig.take_profit_1 == patched["vwap"].vwap        # TP1 = VWAP 중앙회귀
    assert sig.trade_style == "scalp"


def test_coordinate_signs_long(patched):
    """long: SL < entry < TP1 ≤ TP2, TP1=VWAP 중앙 (entry 를 하단 1σ 밖으로 세팅)."""
    patched["vwap"] = _vwap(vwap=104.0, u1=107.0, l1=101.0, u2=110.0, l2=98.0, price=100.0)
    sig = _engine_with(["long"] * 5).evaluate(_Snap(close=100.0))
    assert sig is not None
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2
    assert sig.take_profit_1 == patched["vwap"].vwap


def test_vwap_position_mismatch_failsafe(patched):
    """consensus=long 인데 가격이 하단 1σ 밖으로 신장 안 됨(중앙 위) → 신장 전제 불성립 → 미발화."""
    patched["vwap"] = _vwap(vwap=98.0, u1=101.0, l1=95.0, u2=104.0, l2=92.0, price=100.0)
    assert _engine_with(["long"] * 5).evaluate(_Snap(close=100.0)) is None   # entry(100) > lower_1σ(95)


def test_missing_vwap_or_atr_failsafe(patched):
    patched["vwap"] = None
    assert _engine_with(["short"] * 5).evaluate(_Snap()) is None
    patched["vwap"] = _vwap()
    patched["atr"] = None
    assert _engine_with(["short"] * 5).evaluate(_Snap()) is None


def test_insufficient_candles(patched):
    assert _engine_with(["short"] * 5).evaluate(_Snap(n=10)) is None


# ── 펀딩 수취 틸트 ───────────────────────────────────────────────────────────
def test_funding_tilt_direction(patched):
    """short 신호: 양수 펀딩(short 수취)=가산 > 음수 펀딩(short 지불)=감산."""
    recv = _engine_with(["short"] * 5).evaluate(_Snap(close=100.0, funding_rate=0.001))
    pay = _engine_with(["short"] * 5).evaluate(_Snap(close=100.0, funding_rate=-0.001))
    assert recv is not None and pay is not None
    assert recv.analysis_score > pay.analysis_score


def test_funding_tilt_mirror_for_long(patched):
    """long 신호: 음수 펀딩(long 수취)=가산 > 양수 펀딩(long 지불)=감산."""
    patched["vwap"] = _vwap(vwap=104.0, u1=107.0, l1=101.0, u2=110.0, l2=98.0, price=100.0)
    recv = _engine_with(["long"] * 5).evaluate(_Snap(close=100.0, funding_rate=-0.001))
    pay = _engine_with(["long"] * 5).evaluate(_Snap(close=100.0, funding_rate=0.001))
    assert recv is not None and pay is not None
    assert recv.analysis_score > pay.analysis_score


# ── 격리(구성엔진 예외) ──────────────────────────────────────────────────────
def test_sub_engine_exception_isolated(patched):
    """구성엔진 1개 raise 해도 나머지 합의로 발화(번들 흐름 보호)."""
    eng = _engine_with(["short"] * 6, raises_idx=0)
    sig = eng.evaluate(_Snap(close=100.0))
    assert sig is not None and sig.side == "short"


def test_reason_notes_range_kill(patched):
    sig = _engine_with(["short"] * 5).evaluate(_Snap(close=100.0))
    assert sig is not None and "range_kill" in sig.reason


# ── 독립성 보정 (상관 votes 인플레 할인 α·√(N_eff/K)) ────────────────────────
def test_neff_discount_zero_corr_alpha_unchanged(patched):
    """ρ̄=0(무상관) → N_eff=K → α 불변 → 5 short 발화(patched=zero-corr lookup)."""
    sig = _engine_with(["short"] * 5).evaluate(_Snap(close=100.0))
    assert sig is not None and sig.side == "short"


def test_neff_discount_high_corr_shrinks_alpha(patched, monkeypatch):
    """ρ̄ 高(강상관 0.95) → N_eff↓ → α 축소 → 동일 5 short 미발화(votes 인플레 할인)."""
    monkeypatch.setattr(rb, "load_corr_lookup", lambda *a, **k: (lambda x, y: 0.95))
    assert _engine_with(["short"] * 5).evaluate(_Snap(close=100.0)) is None


# ── 경계·weight-floor·funding None ───────────────────────────────────────────
def test_equal_weight_four_engines_exact_boundary_fires(patched):
    """등가중 4 short → |alpha|=2.0 정확경계(≥임계, 경계 포함) → 발화. 3표(√3≈1.73)면 미발화."""
    sig = _engine_with(["short"] * 4).evaluate(_Snap(close=100.0))
    assert sig is not None and sig.side == "short"
    assert _engine_with(["short"] * 3).evaluate(_Snap(close=100.0)) is None


def test_weight_floor_score_zero_still_counts(patched):
    """analysis_score=0 구성엔진도 _WEIGHT_FLOOR(=1)로 1표 → 4표면 |alpha|=2.0 발화(0표 취급 아님)."""
    sig = _engine_with(["short"] * 4, scores=[0, 0, 0, 0]).evaluate(_Snap(close=100.0))
    assert sig is not None and sig.side == "short"


def test_funding_none_neutral_no_tilt(patched):
    """funding_rate=None → funding_sign='?' → 수취/지불 어느 쪽도 아님 → 틸트 0(flat 과 동일 점수)."""
    none_sig = _engine_with(["short"] * 5).evaluate(_Snap(close=100.0, funding_rate=None))
    flat_sig = _engine_with(["short"] * 5).evaluate(_Snap(close=100.0, funding_rate=0.0))
    assert none_sig is not None and flat_sig is not None
    assert none_sig.analysis_score == flat_sig.analysis_score


# ── 운영자 on/off 표결 제외 (lifecycle 억제 + taxonomy 플래그) ────────────────
def test_lifecycle_shadow_engine_excluded_from_vote(patched, monkeypatch):
    """lifecycle shadow(EXPERIMENTAL/AUTO_SUPPRESSED) 구성엔진은 번들 표결에서 제외 → 표수 감소로 미발화."""
    monkeypatch.setattr(rb._lc, "is_excluded_from_eval", lambda name: False)
    # 4 short = |alpha|2.0 발화 경계. 그 중 E3 을 shadow 억제 → 3표 → |alpha|<2 → 미발화.
    monkeypatch.setattr(rb._lc, "is_shadow_only", lambda name: name == "E3")
    assert _engine_with(["short"] * 4).evaluate(_Snap(close=100.0)) is None
    # 대조: 억제 없음 → 4표 → 발화.
    monkeypatch.setattr(rb._lc, "is_shadow_only", lambda name: False)
    assert _engine_with(["short"] * 4).evaluate(_Snap(close=100.0)) is not None


def test_lifecycle_maintenance_engine_excluded_from_vote(patched, monkeypatch):
    """정비중(DISABLED_MAINTENANCE, is_excluded_from_eval) 구성엔진도 표결 제외."""
    monkeypatch.setattr(rb._lc, "is_shadow_only", lambda name: False)
    monkeypatch.setattr(rb._lc, "is_excluded_from_eval", lambda name: name == "E3")
    assert _engine_with(["short"] * 4).evaluate(_Snap(close=100.0)) is None


def test_env_off_taxonomy_engine_excluded_from_vote(patched, monkeypatch):
    """taxonomy 플래그 OFF 구성엔진(VWAPBandReversion)은 번들 표결 제외 → 운영자 off 존중."""
    monkeypatch.setattr(rb._lc, "is_shadow_only", lambda name: False)
    monkeypatch.setattr(rb._lc, "is_excluded_from_eval", lambda name: False)
    fakes = [_FakeEngine("short", 60, name=f"E{i}") for i in range(3)]
    fakes.append(_FakeEngine("short", 60, name="VWAPBandReversion"))
    eng = RangeBundleSignalEngine()
    eng._engines = tuple(fakes)
    monkeypatch.setenv("CRYPTO_VWAP_BAND_REVERSION_ENABLED", "1")
    assert eng.evaluate(_Snap(close=100.0)) is not None      # 4표(flag on) → 발화
    monkeypatch.setenv("CRYPTO_VWAP_BAND_REVERSION_ENABLED", "0")
    assert eng.evaluate(_Snap(close=100.0)) is None          # flag off → 3표 → 미발화


def test_alpha_z_nonpositive_env_falls_back(patched, monkeypatch):
    """CRYPTO_RANGE_ALPHA_Z ≤0 오설정 → 기본값(2.0) 폴백(임계 무력화 방지) → 2표는 여전히 미발화."""
    monkeypatch.setenv("CRYPTO_RANGE_ALPHA_Z", "0")
    assert rb._alpha_z() == rb._DEFAULT_ALPHA_Z
    assert _engine_with(["short", "short"]).evaluate(_Snap(close=100.0)) is None


# ── 5-SSOT 등재 계약 (monkeypatch 불요 — 실 레지스트리) ───────────────────────
def test_registration_roster_and_maps():
    from trade.strategy.registry import live_engine_logical_names
    from engine.decide.thesis.thesis_type import resolve_thesis_type, ThesisType
    from trade.levels.basis import resolve_sl_basis
    from engine.learn.ai_native.scenario_analyzer import _KNOWN_ENGINES
    from engine.decide.signal.engine_profile import _PROFILES, _PROFILE_EXEMPT

    roster = live_engine_logical_names()
    assert "RangeBundle" in roster
    assert len(roster) == 56
    assert resolve_thesis_type("RangeBundle") == ThesisType.RANGE_REVERSAL
    assert resolve_sl_basis("RangeBundle") == "combined:vwap+atr"
    assert "RangeBundle" in _KNOWN_ENGINES
    assert "RangeBundle" in _PROFILE_EXEMPT and "RangeBundle" not in _PROFILES


def test_strategy_r_range_scalp_owns_bundle():
    from trade.strategy.strategies import STRATEGIES, resolve_signal_owner, validate_registry
    assert validate_registry() == []
    spec = STRATEGIES["R_range_scalp"]
    assert spec.engines == frozenset({"RangeBundle"})
    assert spec.trade_style == "scalp"
    assert spec.state == "ACTIVE"
    assert resolve_signal_owner("RangeBundle") == ("R_range_scalp", "E")
