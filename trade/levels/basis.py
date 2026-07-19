"""trade/levels/basis.py — 엔진별 stop-loss "정직 라벨" 레지스트리 (구 sl_basis_registry.py, Wave1 S5 2026-07-11).

구 `engine/decide/signal/sl_basis_registry.py` 에서 **로직 무변경 이동**(도리 B — 구파일 삭제).

IMP-280 (3d): 경험 로그가 손절 결과를 *어떤 방식의 스탑*에 귀속시킬지 학습하려면, 각 신호의 SL 이
실제로 무엇에 근거하는지(ATR 배수 / 스윙 구조 / 고정% / 청산존 …)를 정직하게 기록해야 한다.

⚠️ 날조 금지 원칙 (CLAUDE.md 0-A): 아래 라벨은 추정이 아니라 **각 엔진의 실제 stop_loss
산출 코드를 직접 읽어** 매핑한 것이다. (2026-06-01 서브에이전트 4기 병렬 감사 — 파일·라인·수식
근거 확보). 엔진이 SL 공식을 바꾸면 이 표도 같이 갱신해야 한다(드리프트 방지 주석 동봉).

⭐ 보존 불변식 (research §A-10):
- last-writer 체인(native → persona → llm → structural → floor → zone_scenario) — executor 스테이지
  순서상 structural(executor.py:744)이 floor(:793)보다 **먼저** 스탬프되므로, floor 가 structural 을
  덮어쓸 수 있다(둘 다 적용되면 실집행 sl_basis="floor").
- ⚠️ 'floor' 라벨은 **두 메커니즘**에서 스탬프된다: (i) scan 시점 entry_distance_floor(entry×min_sl_pct)
  (ii) executor 시점 stops.apply_stop_floor. **Wave 4 learn(L-E, 2026-07-12)에서 라벨 분리**:
  (i)→"entry_floor" · (ii)→"stop_floor". 구 저장 데이터의 "floor" 는 하위호환 유효 라벨로 계속 인식
  (신규 스탬프만 분리 — 소비자[engine_profile attribution·cohort report]는 문자열 그룹핑이라 화이트리스트 없음).
- carve-out 트리거(stop_floor/structural_stop/regime_side_gate/support_resistance_gate 분기)의
  SSOT = `trade.strategy.scenario.types.SCENARIO_SL_BASIS` frozenset(현행 방출 라벨 own_level/
  scenario_structural + legacy "zone_scenario" 하위호환). 소비자는 리터럴이 아니라 이 집합 멤버십을
  본다 — 라벨 추가/변경은 SCENARIO_SL_BASIS 한 곳만 갱신하면 전 carve-out 이 동시 반영된다(§6 SSOT).
  아래 "ZoneScenario" 엔진 매핑이 방출하는 legacy "zone_scenario" 도 그 frozenset 이 커버한다.
- 비활성/미등록 → "" 계약(날조 대신 미상).

통제 어휘 (categorical):
  atr      — stop = entry ± k×ATR
  pct      — entry × (1 ∓ 고정%)
  liq      — 청산 스윕/유동성 갭 경계
  swing    — 스윙 고저/구조 레벨
  combined:DOMINANT+secondary — 두 근거의 max/min (구조 앵커를 DOMINANT 로 명명).
      ⚠️ DOMINANT 는 *명목상* 앵커일 뿐 런타임 보장 아님 — Donchian/Day5m/SessionRange 처럼
      max()/min() + atr fallback 구조는 특정 거래에서 ATR 가 실효 스탑일 수 있다(둘 다 입력이므로 라벨엔 둘 다 표기).
  inherited — 내부 래핑 엔진의 SL 을 그대로 승계(메타 엔진). 내부 엔진 basis 는 소실(귀속 입도 한계).
  structural — 구조 무효화 지점(스윙 저/고점·매물대) 너머로 넓힌 SL (IMP-284 structural_stop, executor 후처리 override).
  persona_atr — 집행 시 IMP-087 PositionPersona 라우터가 ATR 배수로 override 한 경우
                (= 엔진 native 가 아닌, 실제 집행된 스탑의 근거)
"""
from __future__ import annotations

import os
from typing import Dict

# 실집행 stop 이 persona 라우터(IMP-087)에 의해 ATR 배수로 재산출된 경우의 라벨.
PERSONA_OVERRIDE_BASIS = "persona_atr"
# 다운스트림 override 라벨 — 진입 직전 stop 을 다시 바꾸는 단계들(last writer 가 라벨 소유).
LLM_OVERRIDE_BASIS = "llm_atr"      # entry_parameter_policy: sl_atr_mult×atr (ATR 기반)
# ⚠️ 'floor' 이중 스탬퍼 라벨 분리(Wave 4 L-E, 2026-07-12): 두 pct-플로어 메커니즘을 구분.
ENTRY_FLOOR_OVERRIDE_BASIS = "entry_floor"  # scan 시점 entry_distance_floor: entry×min_sl_pct (거리 플로어)
STOP_FLOOR_OVERRIDE_BASIS = "stop_floor"    # executor 시점 stops.apply_stop_floor: pct/ATR 구조 플로어
FLOOR_OVERRIDE_BASIS = "floor"      # 구 통합 라벨 — 하위호환 인식용(신규 스탬프 미사용, 구 데이터 유효)

# 런타임 engine_name(정확 문자열) → native SL basis.
# 값 뒤 주석 = 실제 산출 수식 + 파일:라인 (2026-06-01 감사 근거).
SL_BASIS_BY_ENGINE: Dict[str, str] = {
    # ── 순수 ATR 배수 ──────────────────────────────────────────────
    "Breakdown": "atr",                  # last.close + sl_mult×atr (k 1.5/1.8) breakdown_signal.py:197,204
    "CrowdedSqueeze": "atr",             # entry ∓ 1.1×atr  crowded_squeeze_signal.py:219,228
    "CVDDivergence": "atr",              # entry ∓ 1.2×atr  cvd_divergence_signal.py:138,175
    "FearGreedExtreme": "atr",           # entry ∓ 1.5×atr  fear_greed_signal.py:93,128
    "FundingContrarian": "atr",          # entry ∓ 1.2×atr  funding_contrarian_signal.py:89,126
    "FundingFlow": "atr",                # close ∓ sl_mult×atr (1.3~2.0/symbol) funding_flow.py:117,166
    "LongShortRatioExtreme": "atr",      # entry ∓ 1.0×atr  long_short_ratio_signal.py:89,123
    "LongShortRatioFlatFunding": "atr",  # Phase 4 포켓 — 원본 LSR 위임이라 동일 SL basis
    "MomentumBurst": "atr",              # entry ∓ 1.5×atr  momentum_burst_signal.py:123,163
    "TrendPullback": "atr",              # close ∓ sl_mult×atr (1.5 scalp/1.8 swing) trend_pullback.py:227,234
    "VWAPReclaim": "atr",                # entry ∓ 1.0×atr  vwap_reclaim_signal.py:120,156
    "MTFConfluenceSwing": "atr",         # entry ∓ 1.8×atr  mtf_confluence_swing.py:215,224
    "Scalp1m": "atr",                    # entry ∓ 1.0×atr  scalp_1m_signal.py:154,163
    "Scalp1mAlma": "atr",                # entry ∓ 1.0×atr  scalp_1m_alma_signal.py:194,203
    "Scalp3m": "atr",                    # entry ∓ 1.5×atr  scalp_3m_signal.py:132,141
    "KeltnerRSI": "atr",                 # entry ∓ atr_sl_mult×atr (밴드는 진입조건, 스탑거리는 ATR) keltner_rsi_signal.py:174,183
    "TrendInitiation": "atr",            # entry ∓ sl_atr_factor×atr(1h) 추세초입 trend_initiation_signal.py (S2-b)
    # ── 고정 % ────────────────────────────────────────────────────
    "Tier1FundingCliff": "pct",          # entry×(1∓0.004)  tier1_funding_cliff.py:135,139
    "Tier1LiquidationReentry": "pct",    # entry×(1∓0.01)   tier1_liquidation_reentry.py:311,315
    "Tier1OBIExtreme": "pct",            # entry×(1∓0.004)  tier1_obi_extreme.py:151,155
    # ── 유동성/청산존 ─────────────────────────────────────────────
    "LiquidityGap": "liq",               # entry ∓ (gap_frac×0.5)×entry  liquidity_gap_signal.py:167,174
    "FVGSignal": "combined:liq+atr",     # gap_bottom ∓ 0.3×atr (FVG존 우세) fvg_signal.py:295,302
    "LiquidationRecover": "combined:liq+atr",  # sweep.low ∓ sl_mult×atr (스윕 우세) liquidation_recover.py:103,153
    # ── 스윙/구조 앵커 + ATR 버퍼 ─────────────────────────────────
    "ElliottWave": "combined:swing+atr",       # wave1_start(P0) ∓ 0.3×atr  elliott_wave_signal.py:133,169
    "HTFSwingFailure": "combined:swing+atr",   # swing_h/l ∓ 0.3×atr_4h  htf_swing_failure_signal.py:130,184
    "WyckoffSpring": "combined:swing+atr",     # swing_low − 0.3×atr  wyckoff_spring_signal.py:167
    "WyckoffUTAD": "combined:swing+atr",       # swing_high + 0.3×atr  wyckoff_utad_signal.py:150
    "Day15m": "combined:swing+atr",            # swing_l/h ∓ 0.5×atr  day_15m_signal.py:151,161
    "SessionRangeBreakout": "combined:swing+atr",   # max(range_mid, entry−mult×atr) session_range_breakout_signal.py:332-356
    "SupportDipLong": "combined:support+atr",   # support.price − sl_atr_factor×atr  support_dip_long_signal.py (AB-0023)
    "VWAPBandReversion": "combined:vwap+atr",   # vwap 2σ 밴드 ± sl_atr_mult×atr  vwap_band_reversion_signal.py (AB-0029)
    "RangeBundle": "combined:vwap+atr",          # vwap 2σ 밴드 ± _SL_ATR_BUFFER×atr(VWAPBandReversion 기하 재사용)  range_bundle_signal.py (W2-S6)
    "NakedPOCRevisit": "atr",                   # entry ∓ sl_atr_mult×atr (POC는 TP타깃)  naked_poc_revisit_signal.py (AB-0029)
    "BasisExtremeFade": "combined:swing+atr",   # max/min(entry∓sl_mult×atr, 신호캔들극단∓0.1×atr) — Codex S2: wick 길면 캔들극단(즉시 구조)이 지배 가능 → 둘 다 입력  basis_extreme_fade_signal.py (AB-0029 E7)
    "CrowdFade": "combined:swing+atr",          # max/min(entry∓sl_mult×atr, 신호캔들극단∓0.1×atr) — BasisExtremeFade 와 동일 geometry  crowd_fade_signal.py (IMP-377 A5)
    "MaxPainPin": "combined:swing+atr",         # max/min(entry∓sl_mult×atr, 신호캔들극단∓0.1×atr) — 동일 fade geometry  max_pain_pin_signal.py (IMP-377 A1-ext)
    "GEXReversal": "combined:swing+atr",        # 동일 fade_sl_tp geometry (gex_reversal_signal.py, 2026-07-13)
    "SpotPerpCVD": "combined:swing+atr",        # max/min(entry∓sl_mult×atr, 신호캔들극단∓0.1×atr) — 동일 fade geometry  spot_perp_cvd_signal.py (IMP-377 A2)
    "VolatilityContraction": "combined:swing+atr",  # max(recent_low, sl_atr, bb_mid) volatility_contraction.py:195-199,249-253
    # ── 기타 구조 ─────────────────────────────────────────────────
    "DonchianVolumeBreakout": "combined:donchian+atr",  # max(channel_bound, entry−mult×atr) donchian_volume_breakout_signal.py:236,248
    "FibonacciPullback": "combined:fib+atr",            # fib 0.786/swing ∓ 0.3×atr (fib 우세) fibonacci_pullback_signal.py:107,152
    "Day5m": "combined:supertrend+atr",                 # min(st_line, entry−0.5×atr) day_5m_signal.py:234,243
    "TrendlineBounce": "combined:trendline+atr",        # 빗각 current_value ∓ 0.25×atr(빗각=DOMINANT 무효화 앵커) trendline_bounce_signal.py:_build(_SL_ATR_BUFFER) (S7)
    # ── 메타(승계) ────────────────────────────────────────────────
    "AlBrooks2ndEntry": "inherited",     # stop_loss = chosen(inner).stop_loss  al_brooks_second_entry_signal.py:216
    # ── Phase 5 차트패턴(2026-06-13) — SL = 패턴 극단(swing) ± 0.25~0.5×atr buffer ─────────────
    "DoubleBottom": "combined:swing+atr", "DoubleTop": "combined:swing+atr",
    "HeadAndShoulders": "combined:swing+atr", "InverseHeadAndShoulders": "combined:swing+atr",
    "AscendingTriangle": "combined:swing+atr", "DescendingTriangle": "combined:swing+atr",
    "SymmetricalTriangle": "combined:swing+atr", "RangeBreakout": "combined:swing+atr",
    "BullFlag": "combined:swing+atr", "BearFlag": "combined:swing+atr",
    "RisingWedge": "combined:swing+atr", "FallingWedge": "combined:swing+atr",
    "CupAndHandle": "combined:swing+atr",
    # Phase 6 zone scenario-timed 진입 — SL = structural_sl(구조 너머). scenario_fire.py:65.
    # legacy 라벨 유지(하위호환): 신규 fire 는 own_level/scenario_structural 를 방출하지만, 이 엔진
    # 매핑이 뱉는 "zone_scenario" 는 SCENARIO_SL_BASIS frozenset 이 carve-out 대상으로 커버한다.
    "ZoneScenario": "zone_scenario",
}


def _enabled() -> bool:
    """CRYPTO_SL_BASIS_ENABLED — default ON. OFF 시 라벨 미부착(빈 문자열)."""
    raw = os.environ.get("CRYPTO_SL_BASIS_ENABLED", "1")
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


def resolve_sl_basis(engine_name: str) -> str:
    """엔진 native SL basis 라벨. 미등록/비활성 → "" (날조 대신 미상).

    entry_decision(persona 이전, 엔진 의도) 기록용.
    """
    if not _enabled():
        return ""
    return SL_BASIS_BY_ENGINE.get(engine_name or "", "")


def executed_sl_basis(engine_name: str, persona_applied: bool) -> str:
    """실제 *집행된* stop 의 basis. persona override 시 native 가 아니라 persona_atr.

    trade_log open 레코드(실집행 결과) 기록용. signal 에 stamp 후 executor 가 전달.
    ⚠️ persona 는 stop 을 바꾸는 *첫* 단계일 뿐 — 이후 LLM 진입파라미터/거리플로어가
    stop 을 다시 바꾸면 그 단계가 override_basis() 로 재스탬프(last writer 가 라벨 소유).
    """
    if not _enabled():
        return ""
    if persona_applied:
        return PERSONA_OVERRIDE_BASIS
    return SL_BASIS_BY_ENGINE.get(engine_name or "", "")


def override_basis(kind: str) -> str:
    """진입 직전 stop 을 재산출하는 다운스트림 단계의 basis 라벨 (비활성 시 "").

    kind: 'llm'        → entry_parameter_policy 가 sl_atr_mult 로 SL 재산출 (llm_atr)
          'entry_floor'→ entry_distance_floor 가 min_sl_pct 로 SL 클램프 (entry_floor)
          'stop_floor' → stops.apply_stop_floor 가 pct/ATR 구조 플로어로 클램프 (stop_floor)
          'floor'      → 구 통합 kind(하위호환 — "floor" 반환, 신규 호출자는 위 둘로 분리)
    """
    if not _enabled():
        return ""
    return {
        "llm": LLM_OVERRIDE_BASIS,
        "entry_floor": ENTRY_FLOOR_OVERRIDE_BASIS,
        "stop_floor": STOP_FLOOR_OVERRIDE_BASIS,
        "floor": FLOOR_OVERRIDE_BASIS,
    }.get(kind, "")
