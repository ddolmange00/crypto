# IMP-377 — 전문 트레이더 엣지 마스터 카탈로그 (pro-edge-research)

> 작성: 2026-06-06. 주인님 2차 /goal — 전문 서브에이전트 12도메인 병렬조사(145셋업) → 합성.
> 전체 raw: `pipeline/improvements/pro_edge_research_result.json` (145 셋업 + 합성).
> 핵심: "시장따라 그때그때 동적으로 수치" + 진입 엣지/승률("손절 잘해도 100/100 손절나면 꽝").

## 0. 합성 요약 (145→78 고유)
대규모 중복 클러스터: Spot-Perp CVD / Sweep→FVG·OB Reclaim(SMC) / Funding Settlement Reversion / Liquidation Cluster Magnet.
**이미 커버(동적화 대상, 신규아님)**: FundingContrarian·Tier1FundingCliff·CrowdedSqueeze·LSR / LiquidationRecover·Tier1LiquidationReentry / VolatilityContraction / Wyckoff·HTFSwingFailure / pyramiding·adaptive_exit 8모듈.
**진짜 갭(grep 0)**: ① ICT 스위트(OB/breaker/OTE/SMT/inducement) ② spot CVD 스트림 ③ volume_profile 확장(nPOC/HVN/LVN) ④ anchored-VWAP(event) ⑤ basis_pct(None 고정) ⑥ deribit gamma/max-pain ⑦ top-trader LSR ⑧ **ATR-percentile vol-state** ⑨ vol-targeting 사이징 ⑩ RVOL time-of-day.

## 1. 동적 파라미터 업그레이드 (주인님 핵심 — ROI 순)
| # | target | static→dynamic | integration | impact |
|---|---|---|---|---|
| D1 | **ATR vol-state 축** | regime 3-state(risk만)에 직교 ATR%ile 4-state(CALM/NORMAL/ELEVATED/PANIC) → atr_sl/tp/grade/vol_mult | macro_regime_provider(vol_state) + threshold_resolver(state_factor) + snapshot.vol_state | **high(키스톤)** |
| D2 | **funding_extreme** | 하드코딩 \|fr\|≥0.05% → rolling 분위수(≥85%ile) regime/tier 동적 | threshold_resolver(funding_extreme 키) + 3 funding엔진 | **high(최고ROI)** |
| D3 | ✅**RVOL time-of-day** | avg20 정적 → 동일UTC시각·요일군 중앙값 (실측 시즌성 4.6x). observe 활성, wave-1 3엔진. Codex S0/S1=0 | rvol_tod_provider(완료) + 브레이크아웃 엔진 | high |
| D4 | ✅session entry_permission/liquidity | 시각 if-chain 정적 → regime×RVOL 동적 ±1(정적 ~20% 오류 실측). observe 활성, Codex S0/S1=0. 동적은 BLOCK X(이벤트만) | session_risk_schedule + bot 배선(완료) | high |
| D5 | ✅vol-targeting 사이징 | vol_state 이산 리스크예산 배수(inverse-ATR 이중계산 회피=step function). observe 활성, downside-first, Codex S0/S1=0 | vol_target_sizing(완료)+executor combined_mult | high |
| D6 | ✅적응형청산 vol-state | partial/chandelier/max_hold → vol_state 적응. **3슬라이스 전부 observe 활성**(chandelier+partial+maxhold, SSOT 재사용·하드클램프·치명방향 2층차단·Codex S0/S1=0) | chandelier_stop+partial_exit+triple_barrier+threshold_resolver(완료) | medium |
| D7 | OBI 임계 | \|OBI\|≥0.5 고정·항상 follow → depth정규화 + momentum/MR 모드 | Tier1OBIExtreme + regime | medium |
| D8 | 🔶correlation/heat/cap | regime별 heat·cap·ρ·전환윈도우. **slice1=concurrent+single_symbol observe 활성**(TIGHTEN-ONLY·루즈닝 4중게이트·Codex S0/S1=0). correlation 미터치(IMP-075). heat/window 후속 | risk_engine(완료) | high |
| D9 | OI 동적 | change_pct만 → 절대 OI 시계열 + ΔOI 동적임계 | binance_live_client + snapshot | medium |

## 2. 신규 고-엣지 엔진 (evaluate→TradeSignal, default OFF, paper 관측)
| # | 엔진 | 셋업 | pri |
|---|---|---|---|
| E1 | **SpotPerpCVDDivergence** | spot흡수 vs perp청산 z-score div (Hyblock 68.8% 승률) | high |
| E2 | **ICT2022Model** | Sweep→MSS/CHoCH→FVG/OB mitigation 상태머신 | high |
| E3 | OrderBlockMitigation + Unicorn | OB zone + BOS + FVG overlap | high |
| E4 | **NakedPOCRevisit** | 미체결 전일 POC 자석 회귀(~80% 재방문) | high |
| E5 | AnchoredVWAPReclaim | 이벤트앵커 AVWAP break-retest-hold | high |
| E6 | LiquidationClusterMagnet | density-weighted 청산 cluster 자석/grab | high |
| E7 | ✅**BasisExtremeFade** | perp-spot 베이시스 극단 군집 fade (basis_pct wiring 완료=premiumIndex 재사용, Codex S0/S1=0) | high |
| E8 | **OIQuadrantSqueeze** | OI×Price 4사분면 라우터(숏스퀴즈/롱캐피출/롱트랩/신규숏) | high |
| E9 | DeltaAbsorptionReversal | 대량델타 무가격이동 흡수 반전 | medium |
| E10 | **VWAPBandReversion** | range-gated 2σ z-score fade | high |

## 3. 승률 메타게이트 ("100/100 손절" 방지)
- **Confluence Score 등급제(S/A/B/D)** → 차등 risk_pct/leverage(엣지 클수록 크게).
- **vol-of-vol 진입 동결**: ATR% rolling std %ile>90 = 레짐전이(fakeout 최고) → breakout/momentum 동결+size↓. (거래 안 함도 엣지)
- **Regime-Conditional 스위칭(ADX×vol 2D)**: trend↔MR 엔진 활성/억제.
- **Risk-On/Off 전환 휩쏘 가드**: regime flip 직후 N봉 추세진입 보류.
- **Inducement-aware filter**: SMC 진입 전 minor swing sweep 검증.
- **OI×CVD 신규 vs 청산 필터**: 가짜돌파(숏커버) 거름.
- **BTC↔ETH SMT div**, **Composite POC 수렴**, **Stacked imbalance/HVN-LVN**, **Equity-crypto 상관 스위치**.

## 4. 구현 순서 (AB 배정)
1. **AB-0026** D1 vol-state 축(키스톤) — 전 엔진 횡단 동적 + 스톱아웃↓.
2. **AB-0027** D2 funding_extreme + D3 RVOL-tod (최고ROI 동적임계).
3. **AB-0028** 승률 메타게이트(§3) — confluence 등급 + vol-of-vol freeze + regime 스위칭.
4. **AB-0029** 신규 엣지엔진 스위트(§2) — 우선순위 high부터.
5. **AB-0030** D5 vol-targeting + D6 적응형청산 vol-state.
6. (후속) D4/D7/D8/D9, 나머지 엔진.

검증(전건): Codex(signal/quant·risk/safety·learning), 회귀0, 백테=고TF only·분/스캘프=testnet 관측, 과적합 경계, observe→enforce, rollback flag.
</content>
