"""tests/test_range_bundle_signal.py — W2-S6 R_range 레인지 fade 번들 엔진 + 5-SSOT 등재.

RangeBundle = fade family(8엔진) 복합 z-알파 1포지션. 개별 엔진 무변경(추가 논리엔진).
검증: ARM/KILL 게이트 · 복합 알파 부호(-sign(alpha)) · 펀딩 수취 틸트 · 좌표 부호 · 등재 계약(roster 57)
· 캔들부족/지표결측 fail-safe. gate 로직은 classify_trend_range/compute_vwap/wilder_atr 을 결정론
스텁으로 격리해 각 분기를 단독 검증(구성 8엔진은 fake stub 으로 side·strength 주입).

W2-S6 REFUTE accepted 보강: ① lifecycle 억제(shadow/정비)·taxonomy 플래그 OFF 구성엔진의 번들
표결 제외(운영자 on/off 존중) ② 신장 전제(entry 가 fade 방향 1σ 밴드 외곽) + RR1<1 퇴화 seed 차단
③ 독립성 보정(상관 votes 인플레 할인 alpha·√(N_eff/K)) ④ 발화 임계 = 상관-보정 α 1σ(env 기본 1.0 =
N_eff 할인 *후* z-스케일; 구 2.0 은 할인 전 √K 스케일 오적용→prior0.8 데드락)·weight-floor(score=0 →
1표)·funding None 중립·음수 틸트 0 클램프. corr lookup 은 zero-corr 로 격리(patched fixture)해 기존
발화 경로가 α 불변(α_adj=√K)임을 보장, 고상관은 별도 pin 으로 축소(마진 합의 발화→미발화), prior 0.8
미측정 8엔진 전원합의 발화 pin 으로 데드락 수정(구 2.0 미발화 → 신 1.0 발화)을 손계산과 함께 확인.
"""
from __future__ import annotations

import pytest

from trade.observe.analysis.vwap import VWAPValue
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
    """부분 합의(2 short + 1 long, 상쇄) → zero-corr α_adj = 60/√10800 ≈ 0.58 < 1.0 → 미발화.

    새 임계(1.0 = 상관-보정 α 1σ)에서도 순 방향증거가 1σ 미만이면 차단(순 개수 아닌 z-스케일)."""
    assert _engine_with(["short", "short", "long"]).evaluate(_Snap(close=100.0)) is None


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
    """ρ̄ 高(강상관 0.95) → N_eff↓ → α_adj 축소 → 마진 합의(4 short + 1 long)를 발화→미발화로 전환.

    새 임계(1.0)에선 등가중 unanimous(α_adj=√K≥1)는 할인만으론 못 막으므로(N_eff∈[1,N]→√N_eff≥1),
    할인의 실효를 *마진* 합의로 검증: 4s+1l raw α=180/√18000≈1.342. zero-corr(patched)→α_adj=1.342
    발화 / ρ̄=0.95 → N_eff=br_eff(5,0.95)≈1.042 → α_adj=1.342·√(1.042/5)≈0.612 < 1.0 미발화(votes 인플레 할인)."""
    assert _engine_with(["short"] * 4 + ["long"]).evaluate(_Snap(close=100.0)) is not None
    monkeypatch.setattr(rb, "load_corr_lookup", lambda *a, **k: (lambda x, y: 0.95))
    assert _engine_with(["short"] * 4 + ["long"]).evaluate(_Snap(close=100.0)) is None


# ── 경계·weight-floor·funding None ───────────────────────────────────────────
def test_equal_weight_fire_scale_and_boundary(patched):
    """새 임계(1.0) 하 등가중 zero-corr 발화 스케일 = α_adj=√K. 4 short → √4=2.0 발화.

    임계 미달 케이스(2s+1l≈0.58)는 test_below_threshold_no_fire 가 커버. 단일 엔진(K=1) 경계는
    W2-S9 S2 K≥2 합의 요구로 미발화(test_single_engine_no_fire_requires_consensus 참조)."""
    sig = _engine_with(["short"] * 4).evaluate(_Snap(close=100.0))
    assert sig is not None and sig.side == "short"                          # √4=2.0 ≥ 1.0


def test_single_engine_no_fire_requires_consensus(patched):
    """W2-S9 S2: K=1 단독 발화 거부(합의 계약 복원) — α=±w/√(w²)=±1.0 항등이 strict 임계(1.0)를
    weight 무관하게 통과하던 '단일 엔진 복제기' 퇴화 차단. K=2 동의는 그대로 통과(발화)."""
    assert _engine_with(["short"]).evaluate(_Snap(close=100.0)) is None       # K=1 → 미발화
    sig = _engine_with(["short", "short"]).evaluate(_Snap(close=100.0))        # K=2 → 발화(α_adj=√2)
    assert sig is not None and sig.side == "short"


def test_rho_prior_env_reused_by_bundle_discount(patched, monkeypatch):
    """W2-S9 S2: 미측정 페어 α 할인이 mixing env(CRYPTO_MIXING_RHO_PRIOR)를 소비(이원화 봉합).

    5 short + 1 long(raw α=4/√6=1.633) 미측정(corr None) 마진 케이스: prior 0.8(default) → N_eff=1.2
    → α_adj≈0.73<1.0 미발화 / prior 0.3 → N_eff=2.4 → α_adj≈1.03≥1.0 발화. env 를 만졌을 때 번들
    발화 selectivity 가 실제로 따라 변함을 pin(구: 하드코딩 0.8 로 env 무시)."""
    monkeypatch.setattr(rb, "load_corr_lookup", lambda *a, **k: (lambda x, y: None))  # 전 페어 미측정
    monkeypatch.delenv("CRYPTO_MIXING_RHO_PRIOR", raising=False)                        # default 0.8
    assert _engine_with(["short"] * 5 + ["long"]).evaluate(_Snap(close=100.0)) is None
    monkeypatch.setenv("CRYPTO_MIXING_RHO_PRIOR", "0.3")                                # prior 낮춤
    sig = _engine_with(["short"] * 5 + ["long"]).evaluate(_Snap(close=100.0))
    assert sig is not None and sig.side == "short"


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
# 표결 제외 검증 구성(새 임계 1.0): E0/E1 short(w100) + E2 long(w75, 상시 반대) + E3 short(w100, 피제외).
# E3 포함 → 3 short+1 long α_adj=225/√35625≈1.19 ≥1.0 발화 / E3 제외 → 2 short+1 long α_adj=125/√25625
# ≈0.78 <1.0 미발화. 제외가 표를 실제로 빼는지를 마진 있게(1.19 vs 0.78) 검증(구 4→3표 √K 경계는 임계
# 1.0 에선 둘 다 발화라 무효 → 반대표를 상시 배치해 제외의 실효를 분리).
_VOTE_SIDES = ["short", "short", "long", "short"]
_VOTE_SCORES = [100, 100, 75, 100]


def test_lifecycle_shadow_engine_excluded_from_vote(patched, monkeypatch):
    """lifecycle shadow(EXPERIMENTAL/AUTO_SUPPRESSED) 구성엔진은 번들 표결에서 제외 → 표 감소로 미발화."""
    monkeypatch.setattr(rb._lc, "is_excluded_from_eval", lambda name: False)
    # E3(short 지지표)을 shadow 억제 → 2 short+1 long(α_adj≈0.78) → 미발화.
    monkeypatch.setattr(rb._lc, "is_shadow_only", lambda name: name == "E3")
    assert _engine_with(_VOTE_SIDES, _VOTE_SCORES).evaluate(_Snap(close=100.0)) is None
    # 대조: 억제 없음 → E3 포함 3 short+1 long(α_adj≈1.19) → 발화.
    monkeypatch.setattr(rb._lc, "is_shadow_only", lambda name: False)
    assert _engine_with(_VOTE_SIDES, _VOTE_SCORES).evaluate(_Snap(close=100.0)) is not None


def test_lifecycle_maintenance_engine_excluded_from_vote(patched, monkeypatch):
    """정비중(DISABLED_MAINTENANCE, is_excluded_from_eval) 구성엔진도 표결 제외 → E3(지지표) 제외 시 미발화."""
    monkeypatch.setattr(rb._lc, "is_shadow_only", lambda name: False)
    monkeypatch.setattr(rb._lc, "is_excluded_from_eval", lambda name: name == "E3")
    assert _engine_with(_VOTE_SIDES, _VOTE_SCORES).evaluate(_Snap(close=100.0)) is None


def test_env_off_taxonomy_engine_excluded_from_vote(patched, monkeypatch):
    """taxonomy 플래그 OFF 구성엔진(VWAPBandReversion)은 번들 표결 제외 → 운영자 off 존중.

    E0/E1 short(w100) + E2 long(w75, 상시 반대) + VWAPBandReversion short(w100, 플래그 게이트).
    flag on → 3 short+1 long(α_adj≈1.19) 발화 / flag off → VWAP 제외 2 short+1 long(α_adj≈0.78) 미발화."""
    monkeypatch.setattr(rb._lc, "is_shadow_only", lambda name: False)
    monkeypatch.setattr(rb._lc, "is_excluded_from_eval", lambda name: False)
    fakes = [_FakeEngine("short", 100, name="E0"), _FakeEngine("short", 100, name="E1"),
             _FakeEngine("long", 75, name="E2"),
             _FakeEngine("short", 100, name="VWAPBandReversion")]
    eng = RangeBundleSignalEngine()
    eng._engines = tuple(fakes)
    monkeypatch.setenv("CRYPTO_VWAP_BAND_REVERSION_ENABLED", "1")
    assert eng.evaluate(_Snap(close=100.0)) is not None      # flag on → 발화
    monkeypatch.setenv("CRYPTO_VWAP_BAND_REVERSION_ENABLED", "0")
    assert eng.evaluate(_Snap(close=100.0)) is None          # flag off → VWAP 제외 → 미발화


def test_alpha_z_nonpositive_env_falls_back(patched, monkeypatch):
    """CRYPTO_RANGE_ALPHA_Z ≤0 오설정 → 기본값(1.0) 폴백(임계 무력화 방지) → 부분합의는 여전히 미발화.

    ≤0 이 그대로 쓰이면 abs(alpha)<0 이 항상 False → 게이트 무력화(전량 발화). 폴백이 이를 막는지를
    sub-1σ 합의(2s+1l, α_adj≈0.58)로 검증 — 폴백 실패 시 발화, 정상 폴백 시 미발화."""
    monkeypatch.setenv("CRYPTO_RANGE_ALPHA_Z", "0")
    assert rb._alpha_z() == rb._DEFAULT_ALPHA_Z
    assert _engine_with(["short", "short", "long"]).evaluate(_Snap(close=100.0)) is None


def test_funding_tilt_negative_env_clamped(monkeypatch):
    """CRYPTO_RANGE_FUNDING_TILT 음수 오설정 → 0 하한 클램프(수취/지불 부호 반전 차단, S3 가드)."""
    monkeypatch.setenv("CRYPTO_RANGE_FUNDING_TILT", "-5")
    assert rb._funding_tilt() == pytest.approx(0.0)
    monkeypatch.setenv("CRYPTO_RANGE_FUNDING_TILT", "3.5")
    assert rb._funding_tilt() == pytest.approx(3.5)   # 양수는 그대로


def test_prior08_eight_engine_unanimous_fires_under_new_threshold(patched, monkeypatch):
    """S1 데드락 수정 pin: 미측정 페어(prior ρ̄=0.8) 하 8엔진 전원합의가 새 임계(1.0)에서 발화.

    손계산: raw α=√8=2.8284, N_eff=br_eff(8,0.8)=8/(1+7·0.8)=8/6.6=1.2121,
    α_adj=α·√(N_eff/8)=2.8284·√(1.2121/8)=√1.2121≈1.1010.
    구 임계 2.0: 1.1010 < 2.0 → 데드락(전원합의도 수학적 발화불가). 신 임계 1.0: 1.1010 ≥ 1.0 → 발화.
    load_corr_lookup 을 전 페어 None(미측정) 으로 격리 → effective_breadth 기본 rho_prior(0.8) 경로."""
    monkeypatch.setattr(rb, "load_corr_lookup", lambda *a, **k: (lambda x, y: None))
    sig = _engine_with(["short"] * 8).evaluate(_Snap(close=100.0))
    assert sig is not None and sig.side == "short"


# ── 5-SSOT 등재 계약 (monkeypatch 불요 — 실 레지스트리) ───────────────────────
def test_registration_roster_and_maps():
    from trade.strategy.registry import live_engine_logical_names
    from trade.entry.thesis_type import resolve_thesis_type, ThesisType
    from trade.levels.basis import resolve_sl_basis
    from trade.learn.ai_native.scenario_analyzer import _KNOWN_ENGINES
    from trade.strategy.engine_profile import _PROFILES, _PROFILE_EXEMPT

    roster = live_engine_logical_names()
    assert "RangeBundle" in roster
    assert len(roster) == 57   # +GEXReversal (2026-07-13 알파 팩토리)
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
