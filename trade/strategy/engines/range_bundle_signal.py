"""trade/strategy/engines/range_bundle_signal.py — R_range 레인지 fade 번들 엔진 (Wave 2 S6, 수익 레버 #4).

설계 SSOT = flow_V2/03_strategy_scenario/research.md Track B-3 · whitepaper/03 §2-3-1(R_range_scalp).
대표님 도리: fade family(8 엔진)를 **하나의 레인지 전략으로 번들** — 개별 엔진 독립 발화는 그대로
두고(다양성 보존), 본 엔진은 그들의 당해 스냅샷 발화를 **복합 z-알파 1포지션**으로 합성하는 *추가*
논리엔진이다. 발주/enqueue/risk 판정은 하지 않는다(단일경로 불변식: scan → 전략 태깅 → zone_scenario
→ 큐 → fire → executor). 소속 전략 = R_range_scalp(strategies.py, E-fire).

핵심 로직(연구 B-3 그대로):
  1. **ARM 게이트** — ADX(14)<20 ∧ Hurst<0.45 ∧ Kaufman ER<0.30. 전부 기존 산출 재사용
     (regime_classifier.classify_trend_range 가 세 값을 한 콜에 반환 — 신규 지표 구현 0). ADX/Hurst
     둘 중 하나라도 미산출(None)이면 국면 미확정 → 미발화(보수). ER 미산출이면 ADX+Hurst 2조건으로
     축소(ER 은 tertiary 확증, fail-open).
  2. **복합 알파** — 구성 8 fade 엔진을 당해 스냅샷으로 평가, 발화한 엔진의 (side·strength)를 **가중
     Stouffer z-결합**으로 합성한다. 각 fade 엔진의 side 는 이미 *반대 방향 시장 신장*을 뜻하므로
     (예: VWAPBandReversion below_2σ→롱=가격이 아래로 신장), 엔진의 "시장 신장 부호"를
     stretch = -side_sign(long=+1) 로 정의하고 strength(analysis_score) 를 가중치로 둔다.
       alpha = Σ(stretch_i·w_i) / sqrt(Σ w_i²)   (양수 = 위로 과신장/과열, 음수 = 아래로 과신장)
     상관 할인(아래) 뒤 |alpha_adj| ≥ 임계(env CRYPTO_RANGE_ALPHA_Z, 기본 1.0)일 때만 발화. 임계는
     상관-보정된 α(진짜 독립 증거의 z-스케일) 기준 — 1.0 = 순 독립증거 1σ 이상. 순 개수 임계(√K)를
     N_eff 할인 *전* 스케일로 잡아 할인 *후* 값에 그대로 적용하면(구 기본 2.0) 스케일 불일치로
     prior 0.8 지배 구간에서 8엔진 전원합의도 α_adj≈1.10<2.0 → 수학적 발화불가(데드락). 그래서 임계를
     할인-후 z-스케일(1.0)로 재정의한다. ARM 국면 게이트·1σ 신장 전제·펀딩 틸트가 co-gate 로 이미
     선별을 수행한다(임계 단독이 셀렉터가 아님). 미검증 prior — 페이퍼 성적으로 보정.
     신호 방향 = **-sign(alpha)** = 과신장을 되돌리는 fade 방향(= 발화 엔진들의 가중 합의 방향).
     구성 엔진 표결은 운영자 on/off(lifecycle 억제·taxonomy 플래그 OFF)를 존중해 제외한다
     (다양성 보존은 개별 독립 발화경로 몫). 상관된 votes 인플레는 mixing SSOT(effective_breadth,
     Buckle N_eff)로 할인 — alpha_adj = alpha·√(N_eff/K)(미측정 페어 = mixing 동일 prior 재사용,
     이원화 금지). 신장 전제 = entry 가 fade 방향 1σ 밴드 외곽 이상(VWAPBandReversion 기하 재사용).
  3. **펀딩 수취 틸트** — 신호 방향이 펀딩 *수취* 측(양수 펀딩→short 수취 / 음수 펀딩→long 수취)이면
     analysis_score 가산, *지불* 측이면 감산(env CRYPTO_RANGE_FUNDING_TILT 가중).
  4. **KILL 서킷브레이커** — ADX>25 또는 Hurst>0.55 면 엔진 레벨 미발화(레인지 전제 붕괴). 진입
     시점엔 ARM 게이트(ADX<20 ∧ Hurst<0.45)에 **행동상 포섭**(중복)이며, 보유 중 청산은 관리층
     소관(이 슬라이스 밖) → TradeSignal.reason 에 range_kill 조건을 명기해 인계. ⚠️ range_kill 은
     현재 reason *텍스트* 로만 전달 — 구조화 필드(관리층 파싱용)는 Wave 3 관리층 배선 시 사전
     분리 예정(§3-J latent coupling 사전 명시).

좌표(seed — fire 권위는 zone_scenario): 레인지 중앙 회귀 기하 = TP1=VWAP(중앙), SL=밴드 경계 밖
±ATR 버퍼, TP2=반대 1σ or 2.5R. 기존 VWAPBandReversion 기하(vwap_band_reversion_signal.py) 재사용
→ sl_basis="combined:vwap+atr" 정합. 신호 방향과 VWAP 위치가 불일치(예: long 인데 가격이 중앙 위)
하면 중앙회귀 기하가 성립 불가 → 미발화(fail-safe).
  좌표 게이트는 두 독립 필터를 실코드 순서대로 적용하며 신호는 **둘 다** 통과해야 성립한다:
  ① **1σ 신장 전제** — entry 가 fade 방향 1σ 밴드 외곽 이상(long=lower_1σ 이하 / short=upper_1σ 이상)
     이어야 fade 여지(과신장)가 있다(미신장 = 미발화). VWAPBandReversion 밴드 기하 재사용.
  ② **RR1≥1 게이트** — 중앙(VWAP)까지의 보상(long=tp1−entry / short=entry−tp1)이 밴드+ATR버퍼 리스크
     이상이어야 한다(보상<리스크 = 퇴화 seed → 미발화). ①이 진입 여지를, ②가 중앙회귀 보상이 리스크를
     덮는지를 각각 검문 — 상호보완(둘은 서로를 함의하지 않으므로 순차 AND 로 둘 다 요구).

**그리드 금지(연구 B-3):** 대칭가격 그리드는 기대값 0(수익이 전부 드리프트 의존 = 위장된 short-vol
꼬리폭탄, peer-reviewed) → 번들은 단일 방향 fade 1포지션·단일 예산으로만 운용한다(격자 배치 금지).

trade_style="scalp"(역추세 타이트). engine_name="RangeBundle". env: CRYPTO_RANGE_BUNDLE_ENABLED
(taxonomy plugin 게이트, default ON, =0 가역 OFF).

⚠️ 미검증 prior(0-A, load-bearing 금지 — 페이퍼 섀도우 성적표로 자체 확정 대상): CRYPTO_RANGE_ALPHA_Z
(1.0), CRYPTO_RANGE_FUNDING_TILT(5.0), _ER_ARM(0.30), _SL_ATR_BUFFER(0.5), 점수 상수. ADX/Hurst
임계는 regime_classifier 의 문헌값(Wilder ADX 20/25 · Lo Hurst 0.45/0.55) 재사용(SSOT 단일).
"""
from __future__ import annotations

import logging
import math
import os
from typing import List, Optional, Tuple

from engine.observe.analysis.technical import candle_values, wilder_atr
from engine.observe.analysis.vwap import compute_vwap
from engine.observe.regime.regime_classifier import (
    _ADX_RANGE,      # 20.0 — Wilder ADX 횡보 임계(문헌 SSOT)
    _ADX_TREND,      # 25.0 — Wilder ADX 강추세 임계(KILL)
    _HURST_RANGE,    # 0.45 — Lo R/S 평균회귀 임계(문헌 SSOT)
    _HURST_TREND,    # 0.55 — Lo R/S 지속 임계(KILL)
    classify_trend_range,
    funding_sign,
)
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines import engine_lifecycle as _lc
from trade.strategy.mixing import consensus_rho_prior, effective_breadth, load_corr_lookup
from trade.strategy.engines.basis_extreme_fade_signal import BasisExtremeFadeEngine
from trade.strategy.engines.crowd_fade_signal import CrowdFadeEngine
from trade.strategy.engines.funding_contrarian_signal import FundingContrarianSignalEngine
from trade.strategy.engines.long_short_ratio_signal import LongShortRatioFlatFundingEngine
from trade.strategy.engines.max_pain_pin_signal import MaxPainPinEngine
from trade.strategy.engines.multi_tf.scalp_3m_signal import Scalp3mSignalEngine
from trade.strategy.engines.spot_perp_cvd_signal import SpotPerpCVDEngine
from trade.strategy.engines.trend_pullback import TradeSignal
from trade.strategy.engines.vwap_band_reversion_signal import VWAPBandReversionEngine

logger = logging.getLogger("crypto.trade.strategy.engines.range_bundle")

_ATR_PERIOD = 14
_MIN_CANDLES = 30                 # classify_trend_range(ADX 2·14+1) + VWAP/ATR 여유
_MIN_CONTRIBUTORS = 2             # 번들 발화 최소 동의 엔진 수(합의 계약 복원, W2-S9 S2). K=1 은
#                                   alpha=±w/√(w²)=±1.0 항등이라 strict z-임계(1.0)를 weight 무관하게
#                                   통과 → '복합 합의 번들'이 단일 엔진 복제기로 퇴화. 최소 2 엔진 합의
#                                   요구(단일 엔진의 *독립* 발화 경로는 그대로 보존 = 다양성 불변).
_ER_ARM = 0.30                    # Kaufman ER ARM 임계(미검증 prior — regime range 0.20 < 0.30 < trend 0.40)
_WEIGHT_FLOOR = 1.0               # strength 가중치 하한(analysis_score 0 방어 — 발화=최소 1표)
_SL_ATR_BUFFER = 0.5              # 밴드 경계 밖 ATR 버퍼(VWAPBandReversion 기하 미러). 미검증 prior.
_RR_TP2 = 2.5                     # TP2 최소 R 배수(VWAPBandReversion 미러). 미검증 prior.
_SCORE_BASE = 55                  # 기저 점수(fade 엔진 baseline 정합). 미검증 prior.
_SCORE_ALPHA_K = 8.0              # |alpha| 임계 초과분당 점수 가산. 미검증 prior.
_SCORE_FLOOR = 50
_SCORE_CAP = 70
_DEFAULT_ALPHA_Z = 1.0            # |alpha_adj| 발화 임계 = 상관-보정 α 1σ(N_eff 할인 *후* 값 기준). 구
#                                   2.0=할인 전 √K 스케일을 할인 후 값에 오적용→prior0.8 데드락(8엔진 전원
#                                   합의도 α_adj≈1.10<2.0). env CRYPTO_RANGE_ALPHA_Z. 미검증 prior.
_DEFAULT_FUNDING_TILT = 5.0       # 펀딩 수취/지불 ±틸트. env CRYPTO_RANGE_FUNDING_TILT. 미검증 prior.


def _alpha_z() -> float:
    try:
        v = float(os.environ.get("CRYPTO_RANGE_ALPHA_Z", _DEFAULT_ALPHA_Z))
    except (TypeError, ValueError):
        return _DEFAULT_ALPHA_Z
    # 오설정 가드: ≤0 임계는 abs(alpha)<z 를 항상 False 로 만들어 게이트를 무력화(전량 발화) →
    # 기본값 폴백(0-A: env drift 로 임계가 무력화되지 않게).
    return v if v > 0.0 else _DEFAULT_ALPHA_Z


def _funding_tilt() -> float:
    try:
        v = float(os.environ.get("CRYPTO_RANGE_FUNDING_TILT", _DEFAULT_FUNDING_TILT))
    except (TypeError, ValueError):
        return _DEFAULT_FUNDING_TILT
    # 부호 반전 오설정 가드: 음수 틸트는 수취측 감산·지불측 가산으로 틸트 방향을 뒤집는다 → 0 하한 클램프.
    return max(0.0, v)


def _safe_eval(engine: object, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
    """구성 엔진 1개 evaluate 격리(예외 → None) — 한 엔진 raise 가 번들 전체를 깨지 않게.

    registry.EngineRegistry.safe_evaluate 와 동일 취지지만, engines→registry 상향 의존(W2-S4 에서
    해소한 방향)을 재도입하지 않으려 로컬 최소 wrapper 로 둔다(엔진 패키지 자기완결 — 표결 제외에
    쓰는 registry 소비는 _operator_disabled 안 지연 import 로만 격리).

    ⚠️ data_requirements 미적용 lock: registry.EngineRegistry.safe_evaluate 와 달리 구성 엔진의
    ``data_requirements`` 사전 체크는 하지 않는다(현재 구성 8 엔진 중 이 속성을 가진 엔진 0 →
    무영향). 향후 구성 엔진이 data_requirements 를 선언하면 여기서도 존중하도록 사전 분리 필요
    (Wave 3 관리층 배선 시 함께 정합 — §3-J latent coupling).
    """
    try:
        return engine.evaluate(snapshot)
    except Exception as exc:  # noqa: BLE001 — 구성 엔진 예외 격리(번들 흐름 보호)
        logger.warning("range_bundle sub-engine fail %s: %s", type(engine).__name__, exc)
        return None


def _operator_disabled(engine: object) -> Optional[str]:
    """운영자가 끈 구성 엔진이면 그 논리명, 아니면 None (번들 표결 제외 판정, W2-S6 REFUTE S2).

    "운영자가 끈 엔진은 번들 표결에서도 빠진다" 계약. 두 SSOT 를 **재사용**(이원화 금지):
      ① lifecycle(engine_lifecycle, 동일 패키지) — DISABLED_MAINTENANCE(is_excluded_from_eval)
         + EXPERIMENTAL/AUTO_SUPPRESSED(is_shadow_only) 는 평가/실발주에서 이미 빠지는 상태.
      ② taxonomy 플러그인 플래그(registry SSOT) OFF — 각 엔진 is_enabled()·로더
         crypto_entry_plugins._plugin_enabled 과 동일 판정(flag + default_enabled). runtime-core
         엔진(spec 없음)은 구조적 상시 → 플래그 게이트 없음.

    registry/ops 는 **지연 import**(호출 시점 소비) — engines→registry 모듈-로드 순환을 재도입하지
    않는다(_safe_eval 자기완결 도리와 정합).
    """
    from trade.strategy.registry import (
        _CRYPTO_ENTRY_PLUGIN_SPECS,
        class_to_logical,
        resolve_logical_name,
    )
    from engine.infra.ops.crypto_entry_plugins import _plugin_enabled

    logical = resolve_logical_name(engine)
    if _lc.is_excluded_from_eval(logical) or _lc.is_shadow_only(logical):
        return logical
    for spec in _CRYPTO_ENTRY_PLUGIN_SPECS:
        if class_to_logical(spec.class_name) == logical and not _plugin_enabled(
            spec.flag, spec.default_enabled
        ):
            return logical
    return None


class RangeBundleSignalEngine:
    """레인지 국면 8 fade 엔진 복합 z-알파 번들(ARM/KILL 게이트 + 펀딩 수취 틸트)."""

    engine_name = "RangeBundle"

    def __init__(self) -> None:
        # 구성 fade family — 개별 엔진의 독립 발화 경로와 무관한 *번들 전용* 인스턴스(무변경 소비).
        # 번들 자체 게이트 = 하나의 논리엔진(CRYPTO_RANGE_BUNDLE_ENABLED). 단 구성 엔진의 *표결*은
        # 운영자 on/off 를 존중한다(W2-S6): lifecycle 억제(정비 DISABLED_MAINTENANCE / shadow
        # EXPERIMENTAL·AUTO_SUPPRESSED)·taxonomy 플래그 OFF 인 엔진은 evaluate 의 _operator_disabled
        # 로 번들 표결에서 제외 — "운영자가 끈 엔진은 번들 표결에서도 빠진다"(Scalp3m 등 구성 엔진
        # 내부 env 체크와 정합). 개별 엔진의 *독립* 발화 경로는 무관(다양성 보존 계약).
        self._engines: Tuple[object, ...] = (
            FundingContrarianSignalEngine(),
            LongShortRatioFlatFundingEngine(),
            CrowdFadeEngine(),
            SpotPerpCVDEngine(),
            BasisExtremeFadeEngine(),
            MaxPainPinEngine(),
            Scalp3mSignalEngine(),
            VWAPBandReversionEngine(),
        )

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        candles = list(getattr(snapshot, "candles_15m", None) or [])
        if len(candles) < _MIN_CANDLES:
            return None

        # ── 1·4. 국면 축(ARM/KILL) — 기존 산출 재사용(classify_trend_range: ADX+Hurst+ER 한 콜) ──
        tr = classify_trend_range(
            candle_values(candles, "high"),
            candle_values(candles, "low"),
            candle_values(candles, "close"),
            adx_period=_ATR_PERIOD,
        )
        if tr is None:
            return None
        adx_v = tr.get("adx")
        hurst_v = tr.get("hurst")
        er_v = tr.get("er")
        if adx_v is None or hurst_v is None:
            return None                                  # 두 primary 축 미확정 = 국면 미상 → 미발화(보수)
        # KILL 서킷브레이커(엔진 레벨): 추세 전개 확증 시 fade 원천 차단. ⚠️ 진입 시점엔 아래 ARM
        # 게이트(ADX<20 ∧ Hurst<0.45)에 **행동상 포섭**된다 — ADX>25/Hurst>0.55 면 ARM 도 이미
        # 미발화. 즉 이 분기는 독립 진입게이트가 아니라 range_kill 임계의 *문서화* + 관리층(청산)
        # 인계 지점이다(보유 청산은 관리층 소관, reason 의 range_kill 로 전달; 구조화 필드는 Wave 3).
        if adx_v > _ADX_TREND or hurst_v > _HURST_TREND:
            return None
        # ARM 게이트: 레인지 확증(ADX<20 ∧ Hurst<0.45 ∧ [ER<0.30 if available]).
        if not (adx_v < _ADX_RANGE and hurst_v < _HURST_RANGE):
            return None
        if er_v is not None and er_v >= _ER_ARM:         # ER 미산출은 통과(2조건 축소, fail-open)
            return None

        # ── 2. 복합 z-알파(구성 엔진 가중 Stouffer 결합) ──
        num = 0.0
        sumsq = 0.0
        contributors: List[str] = []
        contrib_engines: List[str] = []
        for engine in self._engines:
            disabled = _operator_disabled(engine)
            if disabled is not None:
                logger.debug("range_bundle skip operator-off engine %s", disabled)
                continue
            sig = _safe_eval(engine, snapshot)
            if sig is None:
                continue
            side = str(getattr(sig, "side", "") or "").strip().lower()
            if side not in ("long", "short"):
                continue
            # fade side → 시장 신장 부호: long fade = 아래로 신장(-1) · short fade = 위로 신장(+1).
            stretch = 1.0 if side == "short" else -1.0
            w = float(getattr(sig, "analysis_score", 0) or 0.0)
            if not math.isfinite(w):
                continue
            w = max(w, _WEIGHT_FLOOR)
            eng_name = str(getattr(sig, "engine_name", "") or "?")
            num += stretch * w
            sumsq += w * w
            contributors.append(f"{eng_name}:{side}")
            contrib_engines.append(eng_name)

        # W2-S9 S2: 최소 2 엔진 합의 요구(K=1 은 α=±1.0 항등 → 단일 엔진 복제기 퇴화, _MIN_CONTRIBUTORS 참조).
        if len(contributors) < _MIN_CONTRIBUTORS or sumsq <= 0.0:
            return None
        alpha = num / math.sqrt(sumsq)
        if not math.isfinite(alpha):
            return None
        # ── 독립성 보정: 상관된 votes 인플레 할인 (mixing SSOT 재사용 — 이원화 금지) ──
        # 같은 정보원·시장베타를 공유하는 fade 엔진이 동시발화하면 '개수'가 breadth 를 과대평가
        # (Grinold). N_eff=N/(1+(N−1)ρ̄)(Buckle 2004)로 상관 할인 → α_adj=α·√(N_eff/K). 미측정 페어는
        # mixing 과 동일 prior(consensus_rho_prior()=env CRYPTO_MIXING_RHO_PRIOR) 재사용. ρ̄=0→불변, ρ̄↑→축소.
        k_contrib = len(contrib_engines)
        if k_contrib > 1:
            # W2-S9 S2: rho_prior 를 mixing SSOT(env CRYPTO_MIXING_RHO_PRIOR)에서 읽어 전달 — 사이징
            # (consensus_size_mult)과 동일 prior 재사용(이원화 방지). 미전달 시 모듈 상수 0.8 폴백이라
            # env 재보정이 발화 채널에 반영 안 되던 config-fork 봉합.
            n_eff = effective_breadth(load_corr_lookup(), contrib_engines,
                                      rho_prior=consensus_rho_prior())
            if math.isfinite(n_eff) and n_eff > 0.0:
                alpha *= math.sqrt(n_eff / k_contrib)
                if not math.isfinite(alpha):
                    return None
        z_thresh = _alpha_z()
        if abs(alpha) < z_thresh:
            return None

        # 신호 방향 = -sign(alpha) = 과신장을 되돌리는 fade(= 발화 엔진 가중 합의 방향).
        side = "short" if alpha > 0 else "long"

        # ── 좌표 seed(레인지 중앙 회귀 기하, VWAPBandReversion 재사용) ──
        vwap = compute_vwap(candles)
        if vwap is None or vwap.vwap <= 0:
            return None
        atr = wilder_atr(candles, _ATR_PERIOD)
        if atr is None or atr <= 0:
            return None
        entry = float(candles[-1].close)
        if entry <= 0:
            return None
        buffer = _SL_ATR_BUFFER * atr

        if side == "long":
            # 신장 전제(VWAPBandReversion 기하 재사용): 가격이 하단 1σ 밴드 외곽 이상 신장돼야
            # fade 성립(compute_vwap 밴드 재사용 — 신규 수치 발명 0). 미신장 = 미발화.
            if entry > vwap.lower_1sigma:
                return None
            if not entry < vwap.vwap:                    # 중앙회귀 기하(밴드 평탄/std=0 fail-safe)
                return None
            stop_loss = vwap.lower_2sigma - buffer
            risk = entry - stop_loss
            if risk <= 0:
                return None
            tp1 = vwap.vwap
            tp2 = max(vwap.upper_1sigma, entry + _RR_TP2 * risk)
            if not (stop_loss < entry < tp1 <= tp2):
                return None
            if (tp1 - entry) < risk:                     # RR1<1 퇴화 seed 차단(중앙까지 보상<리스크)
                return None
        else:  # short — long 미러
            # 신장 전제: 가격이 상단 1σ 밴드 외곽 이상 신장돼야 fade 성립.
            if entry < vwap.upper_1sigma:
                return None
            if not entry > vwap.vwap:                    # 중앙회귀 기하 fail-safe
                return None
            stop_loss = vwap.upper_2sigma + buffer
            risk = stop_loss - entry
            if risk <= 0:
                return None
            tp1 = vwap.vwap
            tp2 = min(vwap.lower_1sigma, entry - _RR_TP2 * risk)
            if not (tp2 <= tp1 < entry < stop_loss):
                return None
            if (entry - tp1) < risk:                     # RR1<1 퇴화 seed 차단
                return None

        # ── 3. 펀딩 수취 틸트(analysis_score ±) ──
        score = _SCORE_BASE + _SCORE_ALPHA_K * (abs(alpha) - z_thresh)
        score = max(_SCORE_FLOOR, min(_SCORE_CAP, score))
        fsign = funding_sign(getattr(snapshot, "funding_rate", None))
        receiving = (side == "short" and fsign == "pos") or (side == "long" and fsign == "neg")
        paying = (side == "short" and fsign == "neg") or (side == "long" and fsign == "pos")
        tilt = _funding_tilt()
        if receiving:
            score += tilt
        elif paying:
            score -= tilt
        score = max(_SCORE_FLOOR, min(_SCORE_CAP, score))
        analysis_score = int(round(score))

        reason = (
            f"RangeBundle {side}: 레인지 ARM(ADX={adx_v:.0f}<{_ADX_RANGE:.0f}, "
            f"Hurst={hurst_v:.2f}<{_HURST_RANGE:.2f}"
            + (f", ER={er_v:.2f}<{_ER_ARM:.2f}" if er_v is not None else "")
            + f") + 복합 z-알파={alpha:+.2f}(|·|≥{z_thresh:.1f}, {len(contributors)}엔진: "
            f"{', '.join(contributors)}); TP1=VWAP 중앙회귀; "
            f"펀딩={fsign}({'수취+' if receiving else '지불-' if paying else '중립'}); "
            f"range_kill: ADX>{_ADX_TREND:.0f} 또는 Hurst>{_HURST_TREND:.2f} 시 청산(관리층)"
        )
        return TradeSignal(
            symbol=snapshot.symbol,
            side=side,
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=tp1,
            take_profit_2=tp2,
            reason=reason,
            analysis_score=analysis_score,
            trade_style="scalp",
            engine_name="RangeBundle",
            entry_factors=(
                f"레인지 ARM(ADX {adx_v:.0f}<{_ADX_RANGE:.0f} ∧ Hurst {hurst_v:.2f}<{_HURST_RANGE:.2f})",
                f"복합 z-알파 {alpha:+.2f} ({len(contributors)}엔진 합의, |·|≥{z_thresh:.1f})",
                f"VWAP 중앙회귀 fade 1포지션(단일 예산 — 그리드 금지)",
                f"펀딩 {fsign} 틸트({'+' if receiving else '-' if paying else '0'})",
            ),
        )
