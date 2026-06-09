# 선행 진입(Anticipatory Entry) 알고리즘 설계 — "Coiled Inflection"

> 주인님 2026-06-08: 현 1m 스캘프(EMA9/21 cross)가 추세 *끝자락*(FOMO)에서 진입 → 잠깐 꺾일 때
> 손절·시간청산. 목표 = **움직임 터지기 *전에* 포지셔닝 + 끝자락 회피**. 추세 강하면 따라가되 과확장 X.
> 전문 6-도메인 워크플로(wb5nwdp4t, 7 agents) + lead 종합(실코드 전수검증). codex_required.

## 핵심 통찰
현 엔진은 "돌파 캔들이 *이미* 뜬 뒤" 시장가(taker)로 추격 = 끝자락. 데이터: 1m taker momentum=역엣지(승43%).
→ **코일(압축) 중에 방향을 미리 읽어 *코일 안에서* 메이커 지정가로 미리 깔아둔다.** 돌파 캔들 = 이 엔진의 *실격* 조건.

## 통합 결정 흐름
```
ARM (압축 컨텍스트 — 확장된 구간엔 구조적으로 ARM 불가)
  _bb_squeeze(closes_15m)==True (volatility_contraction.py:95)
  AND 가격 아직 밴드 안(BB.lower<close<BB.upper) AND vol_state!='panic'
      │
LEADING-SIGNAL STACK (선행 핵심 — ≥2~3개 같은 side 합의; long+short 충돌→None)
  • spot-perp CVD 흡수 z (cvd_imbalance + order_flow.compute_cvd_series/compute_simple_ofi)
  • OI 빌드업 while 가격 flat (open_interest_change_pct, microstructure['open_interest']['is_surge'])
  • OBI+TFI 북 의도 (microstructure['obi']/['tfi'] same-side, |obi|≥0.2, spread<30bps)
  • 청산 마그넷 근접 (liquidation_map.nearest_long/short_liq_distance_pct) + key_levels
  • VWAP 앵커 (vwap.compute_vwap.position ±1σ 내; ±2σ면 reject=과확장)
      │ side=합의방향, grade=합의수(2=B/3=A/4+=S)
      ▼
FOMO VETO ← 신규 over_extension_gate.py (executor 레벨, 모든 신호 wrap)
  ext_score(0~1, 방향성): block if ≥0.80 또는 hard cap
    (|entry-VWAP|≥2.5ATR / VWAP above_2σ(long) / 연속 3양봉 / 6봉 4ATR 이동 / RSI≥85 / 밴드 이미 돌파)
  중간대(0.55~0.80) → size 0.5 + SEQ QUEUE_PULLBACK 강등
      ▼
SEQ 4-mode (executor.py:741) → SIZE = combined_mult chain (executor.py:1169, 무변경)
      ▼
MAKER-LIMIT (선행 메커니즘): compute_maker_entry_price(maker_entry.py:69) post-only 를
  앵커(VWAP/BB.middle/청산클러스터)에 resting. 밴드 돌파하면 CANCEL(taker 전환 절대 X)
  via pending_maker_lifecycle(executor.py:1217)
```
**FOMO 회피 3중**: ①ARM이 압축 요구 → 확장구간 자체 진입불가 ②over_extension_gate 방향성 cap
③post-only 메이커는 runaway 에 안 채워짐(crossing guard). conviction sizing=OFF 유지(AUC≈0.49).

## 구현 우선순위 (top 3)
1. **`over_extension_gate.py` (FOMO 게이트) — 먼저.** `low_vol_entry_gate.py` 1:1 클론(검증된 패턴), executor.py:929-970 옆 배선, **default ON observe**(행동 0변경, ext 컴포넌트 journal=calibration SSOT). 엔진-무관(전 엔진 동시 개선) + 주인님 "끝자락 회피" 직접 인코딩. 신규 데이터원 0(OHLCV+vwap/ema/atr/rsi).
2. **`PreSqueezeAnticipation` 엔진 — 둘째.** 코일 중 진입(돌파 전), 코드 최대 재사용, 15m 단일 TF, EMA-cross 의 깔끔한 inversion. default OFF observe. setup_primitives.presqueeze_conditions 추가(engine_profile real 측정).
3. **maker-entry 롤아웃** — 얇은 edge→+EV 전환 메커니즘. compute_maker_entry_price+pending_maker_lifecycle 이미 존재(가드됨). CRYPTO_MAKER_ENTRY_ENGINES 에 엔진명 추가.

defer: AccumulationFrontRun(OI baseline key 신규), MagnetAnticipation(데이터 의존 多), 전체 CoiledInflection 오케스트레이터(detector 개별 검증 후).

## 최대 리스크 = 메이커 체결률(fill rate)
지정가가 앵커에서 채워져야 edge 성립. 체결률 낮으면 **역선택**(가격이 와서 채워짐=내가 틀림)만 잡고
맞은 콜은 미체결. maker_entry.py:54 자체가 경고. **make-or-break 미지.**
검증(기존 계측): observe-only + maker_counterfactual_snapshot(maker_entry.py:121)로 cohort 누적 —
①fill rate ②adverse-selection 부호(filled↔net-R 상관) ③price_improvement ④per-engine net-R
(scripts/analyze_mfe_path.py --venue paper, n≥30 enforce gate). fill rate 양호 AND filled net-R ≥ taker
counterfactual 일 때만 enforce/maker 승격. (IMP-357~360 과 동일 observe→cohort→enforce 규율.)

## 안전/게이트
- mainnet endpoint 신규 0(전부 공개 read-only GET). 신규 엔진은 TradeSignal→기존 risk/kill/fee_edge 통과(우회 0).
- codex_required: position_sizing(over_ext size_mult→combined_mult)·gate_policy·stop_loss·learning_loop
  (신규 setup_conditions→engine_profile) → enforce 전 /codex-safety + /codex-quant 필수. 본 설계=breadth-map.

---

## ★ 시나리오 스트레스 핵심 결론 (wdyvlghdx, 66 시나리오 + 43 실패모드 종합) — 추세시작 vs FOMO 판별

> 주인님 핵심 우려("FOMO 막다가 추세시작 놓침") 해결. **결정적 통찰: 가격 geometry(3연속봉·4ATR/6봉·
> RSI≥85·σ위치)는 추세시작과 FOMO 끝자락에서 *완전히 동일*하다.** 따라서 geometry-only FOMO 게이트는
> 진짜 추세시작도 막는다(주인님 악몽). **판별자는 geometry 가 아니라 FLOW.**

### 판별 신호 (신뢰순, 대부분 이미 구현됨)
1. **break-bar RVOL** — 가격↑+RVOL≥1.5~2="모멘텀 지속"(추세시작), 가격↑+RVOL<1.0="얇은 추격"(끝자락). *이미 구현* seq_quality._drift_quality.
2. **CVD 추세**(임펄스 구간 기울기) — 가격과 같은방향 상승=추세, flat/하락=무flow 끝자락.
3. **HTF EMA 정렬**(1h EMA20/50) — entry side==HTF추세. *이미 구현* volatility_contraction:166.
4. **OI 부호화**(CVD/funding 부호로) — OI↑+CVD↑=롱빌드(같은편), OI↑+CVD↓=숏빌드(역방향 함정). microstructure OI signal_side 가 "neutral" 하드코딩이라 *caller 가 부호화 필요*.
5. **funding 추세+crowding** — 상승펀딩+고OI+flat CVD=crowded 끝자락. (현 funding=레벨만, 추세 신규.)
6. **TFI 가 OBI 동조**(anti-spoof) + OBI 부호 ≥2스캔 지속.
7. **σ-breach AND 절대 ATR거리** — 스퀴즈서 σ붕괴→사소한 움직임도 above_2σ 트리거→추세시작 과차단. |entry-VWAP|≥2.5ATR + atr_pct 바닥 동시.
8. **reclaim vs no-reclaim**(스윕 후) — 1~2봉내 reclaim+CVD surge=유동성그랩 진입, no-reclaim+OI하락=진짜 붕괴 회피.
9. **true tick CVD**(stealth 분배) — candle-CVD 는 small-body=delta0 맹점. cvd_values(use_ws=True) or body-weighted.
10. **cross-family 합의**(vote 수 아님) — flow/book/positioning/location 중 ≥2 *패밀리*. OBI+TFI=1패밀리.

**한 줄 crux**: 스퀴즈 패턴 자체는 신호가 아니다(재축적 코일 vs 천정 코일 시각적 동일). 판별=**컨텍스트 번들**:
`OI상승+funding평탄+진짜tickCVD+σ미확장+부모추세무결 = 진입` vs `OI평탄+funding상승/극단+CVD평탄+σ확장+HTF다이버전스 = 차단`.

### 고친 over_extension_gate = **2-factor veto: GEOMETRY(필요) × FLOW-DIVERGENCE(충분)**
원 설계 결함: hard-cap 들을 **OR** → 어느 하나만 떠도 차단 → 진짜 추세시작(이미 2% 간) 차단(주인님 악몽).
```
ext_score = geometry_extension(가격만, 0..1)            # 기존 유지
flow_confirm = flow_quality(CVD기울기, OI부호, RVOL, TFI)  # +확인 .. -다이버전스
  ext<0.55           → PASS (안 늘어남)
  0.55~0.80          → flow_confirm 강하면 PASS(size1.0) else size0.5+QUEUE_PULLBACK
  ext≥0.80 (or hardcap) → flow 강확인(CVD z↑ AND OI같은편빌드 AND TFI같은편 AND RVOL≥2)이면
                          QUEUE_PULLBACK+downsize(하드블록 X) else BLOCK(확장 AND flow다이버전스 AND N연속=끝자락)
```
- **PASS 예**: 확장됐지만 첫확장봉(RVOL≥2)+OI롱빌드+CVD상승+TFI≥0.2 → 차단 안 함(geometry-only=necessary not sufficient).
- **BLOCK 예**: 확장+RVOL<1.0+CVD다이버전스+N연속(넓은봉, VWAP 멀리)+funding상승 → 하드블록.
- anti-false-block 3종: ①σ위치는 절대ATR floor 동반시만 ②ATR/σ 분모 pre-squeeze floor ③RSI≥85 veto 는 position≥above_1σ AND non-trend-regime 일때만.
- 빌드=low_vol_entry_gate 1:1 클론, default ON observe(ext_score+컴포넌트+flow_confirm journal=calibration SSOT).

### stand-down(아예 거래 X): vol_state=panic, 부모추세 부재 코일(=range chop), liq_map 합성이라 standalone leg 금지, 뉴스 vol-regime 급변.
