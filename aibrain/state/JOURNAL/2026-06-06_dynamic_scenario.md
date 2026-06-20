# 2026-06-06 — 동적 LLM 매매 시나리오 시스템 구축 (주인님 /goal)

> IMP-375 마스터 카탈로그(6축 ~50시나리오) → 갭엔진 AB-0020~0025. Phase 3.

## 검증된 사실 (직독 + Codex 교차)
AI Native 두뇌는 이미 라이브(`.env` DRY_RUN=0, Gemini=시장/포지션, ollama 3b=실시간). LLM 포지션 관리 루프 = bot.py:3647→orchestrator.propose_position_action→trigger scorer→action_executor.

## AB-0020 G-REVERSAL — 추세전환 단/장기 분류 (observe-wired, verified)
- 순수 분류기 `engine/observe/analysis/trend_reversal.py`: classify_trend_reversal → TrendReversalReport(kind/horizon/direction/confidence). 증거 4종(EMA cross·swing HH-HL/LH-LL·RSI50·반전캔들). lookahead 0.
- observe wiring: orchestrator.propose_position_action 가 snapshot 캔들로 분류 → observe=journal / enforce=trend_reversal_short/long 트리거.
- **Codex 적대검증 2R(xhigh) S0/S1=0 — verified**. 분류기 S2 4건 + 배선 S2 1건(dedup) 전부 수정.
- 테스트 28(분류기) + 배선 + 전체 회귀 exit 0.

## AB-0021 G-FORCEREFRESH — 이벤트 즉시 재분석 (done, verified)
- `MarketScenarioAnalyzer.seconds_until_refresh_allowed()` + `request_scenario_refresh()` + scenario worker `_force_refresh` Event 조기기상. decision.immediate 또는 confirmed 장기전환 시 호출. 논블로킹(LLM은 worker 스레드), 60s min-interval throttle.
- **Codex 동시성 검증 S0/S1=0 — verified**. S2(force 신호 유실: clear-before-refresh + eta sleep) + S3(decision.immediate) 수정.
- 신규 6테스트 + 전체 회귀 exit 0 (3600+ pass).
- 뉴스 트리거는 AB-0025 로 분리.

## AB-0022 G-CADENCE — provider 역할정렬 + cadence (done, verified)
- 정정: 포지션 5초 점검 이미 가동(settings.monitor_interval_seconds=5).
- 주인님 결정: /goal "position=ollama" vs IMP-371(owner승인 Gemini) 충돌 → "Gemini 유지 + ollama 자동fallback" 택함.
- 구현: Gemini→ollama fallback(llm_client) + circuit breaker(45s timeout×n 스톨 차단) + scenario cadence 30분(1800s).
- **Codex 검증 S0/S1=0 — verified**. S2-1(breaker) 수정, S2-2(무포지션 stale)=defer, S3=defer. 신규 6테스트 + 회귀 0.

## AB-0023 G-DIPBUY — 지지선 역추세 dip-buy 롱 (done, verified, default OFF)
- 신규 `engine/decide/signal/support_dip_long_signal.py` — 4중확인(1h하락+RSI과매도+강도≥4 지지선+방향성 반전캔들). key_levels 첫 소비처. SL=지지선 하단, scalp.
- **Codex quant+safety S0/S1=0 — verified**. S2 5건 중 4건 수정(깨진지지·doji·TP2cap·engine_profile EXEMPT) + S3 2건. S2-3(key_levels off-by-one)=defer.
- 12 테스트 + 회귀 0. default OFF, paper 관측 대기(`CRYPTO_SUPPORT_DIP_LONG_ENABLED`).

## AB-0024 G-LADDER — 이미 구현 완료 (done, verified, 재구축 안 함)
- 0-D 검증: "스윙 1차/2차 분할진입"=IMP-284 완전 구현(ladder_plan/leg_risk_budget/leg2_placement/pending_maker_lifecycle, 동적weights+구조지지선). "차별화"는 leg_risk_budget로 이미 존재. IMP-088 pyramiding도 완성. 둘 다 default OFF.
- **빌드 갭 0 — 이중구현 함정이라 신규코드 안 씀**(verified). 남은 것=활성화(런타임 paper 관측, 한번에 하나).

## 2차 /goal — 전문 트레이더 엣지 조사·구현
- `pro-edge-research` 워크플로(12도메인 145셋업) → 합성. 마스터=`pipeline/improvements/ideas/IMP-377_pro_edge_master_catalog.md`, raw=`pipeline/improvements/pro_edge_research_result.json`. 통합맵=IMP-376.
- 9 동적화 업그레이드(D1~D9) + 10 신규 엔진(E1~E10) + 10 승률 메타게이트.

## AB-0026 D1 ATR vol-state 동적 축 (done, verified, default OFF) — 키스톤
- 신규 `engine/observe/analysis/vol_state.py`(4-state) + threshold_resolver factor(flag-gated) + snapshot.vol_state + 8엔진 배선 + executor grade cutoff 4-hop + backtest parity.
- **Codex S0/S1=0 — verified**. S2 2건(executor grade·backtest parity) + S3 2건 수정. panic SL ×1.6(노이즈손절 회피)·grade_min+8 = "100/100 손절" 직격.
- 부수: SupportDipLong sl_basis registry 누락(AB-0023 잔여) 포착·수정. 18+17 테스트. 활성화 `CRYPTO_VOL_STATE_ENABLED=1`.

## AB-0027 D2 funding_extreme 동적 임계 (done, verified, default OFF)
- threshold_resolver funding_extreme(baseline+vol_state factor) + YAML 18셀 동적(on/off/small_alt) + flag. FundingContrarian·CrowdedSqueeze 동적화(calibration 보존).
- **Codex S0/S1=0 — verified**. resolve() 계약확장(spread 테스트 갱신, production 안전)·funding 정밀도 6자리 수정. enforce-time defer 4건(2-flag·setup앵커·backtest regime·Tier1). 7 테스트.

## AB-0028 승률게이트 — vol-of-vol 진입동결 (done, verified, default off)
- snapshot.vol_of_vol_high + `vol_of_vol_gate.py`(off/observe/enforce, breakout/momentum freeze·MR면제) + executor 배선(observe=journal·enforce=차단·fail-open). "거래 안 함도 엣지" = 100/100 손절 방지.
- **Codex S0/S1=0 — verified**. 수정: 엔진셋 재분류(Scalp3m면제·FundingFlow추가)·observe 메트릭오염 차단·vov current제외+임계90. enforce defer 3건(WS scalp·backtest·임계). 10 테스트.

## AB-0029 E10 VWAPBandReversion 엔진 (done, verified, default OFF)
- 신규 `vwap_band_reversion_signal.py` — range게이트(ADX<20)+VWAP ±2σ fade+climax+반전캔들. 5곳 등록. **Codex quant+safety S0/S1=0 — verified**. σ floor·zero-volume 수정. 8 테스트.

## AB-0029 E4 NakedPOCRevisit 엔진 (done, verified, default OFF)
- 신규 `naked_poc_revisit_signal.py` — prior 36봉 POC(naked) 자석 + 접근 + POC방향 반전캔들 → TP1=POC. 5곳 등록. **Codex S0/S1=0 — verified**. TP1=POC 보존·POC lookback 고정(parity)·short 테스트 수정. 8 테스트.

## 다음 (활성화/후속)
- 신규엔진(AB-0029): E7 BasisExtremeFade(basis wiring), E8 OIQuadrant, E1 SpotPerpCVD, E11 ICT2022.
- 동적화: D3 RVOL-tod, confluence 등급제·regime 스위칭.
## AB-0030 confluence 다엣지 boost (done, verified, default off)
- 0-D: 등급→차등sizing은 기존 완비. 본 항목=base score 무변경 독립엣지 정렬 boost(`confluence_boost.py`, regime/vol_state/vov/funding count→size_mult). executor 곱, off/observe 무영향. **Codex S0/S1=0 — verified**. None/env clamp 수정. 13 테스트.

- AB-0031 regime-conditional 엔진 스위칭(ADX×vol 2D, trend+range·MR+trend 억제) done verified Codex S0/S1=0. scalp면제·env검증 수정. 14테스트.
- **2차 /goal 누적**: 연구 + D1/D2 + AB-0028/0030/0031 게이트 + E10/E4 엔진 = 8 deliverable, 전건 Codex S0/S1=0, 회귀 0, default OFF/off.
- 활성화 트랙: AB-0020 enforce, AB-0023/0024 ON, AB-0025 news, vol-state·funding enforce.
</content>
