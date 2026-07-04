---
type: research
status: active
updated: 2026-07-04
component: manage
tags: [crypto, manage, research]
---

# 09_manage — 자료조사·근거

> 포지션 관리(승격·축소·불타기·손절익절)의 설계 근거. 실코드·문헌·백테 근거 누적. 구 flow/manage/manage/research.md(#12) + monitor/research.md(#13) distill(유실 0).

## 포지션 관리 SOTA (exa position management)
- **R-multiple scale-out**: SL 거리(R) 배수로 부분익절(1R/2R/3R). 각 leg 별 stop 타이트닝.
- **breakeven-after-partial**: 부분익절 후 SL→BE. ⚠️ BE 후 R-multiple 부분익절 정지(stop 거리=0).
- **trailing**: 거리(pips/ATR) + step 기반. ⚠️ 트레일 중 R-multiple 부분익절 미실행.
- ⭐**constant-maximum-loss**: tranche 추가마다 stop 타이트닝 → 총위험 budget 이하(= 프로젝트 leg_risk_budget Σrisk=budget).
- "let winners run" ↔ 부분익절/타임스톱 긴장: TIME_STOP/트레일이 추세 MFE 버림(early exit opportunity cost).
- **CRYPTO 현황**: 출구머신(check_and_act 엄격우선순위)에 MAX_LOSS_R·triple-barrier·adaptive time-stop·BE-R·Chandelier·TP1 partial(SL→BE atomic)·pre-TP trail/giveback 전부 빌드. 부족점 = R-multiple 사다리 부분익절(현 binary TP1+TP2)·RUNNER/EXHAUSTION SSOT 분산.

## 시나리오별 출구 라우팅 (Exa 6 + GitHub, ⑤ A→A')
1. **stop-edge 비대칭**: MR/fade=타이트 stop이 edge 파괴→넓은 구조SL+time-stop / trend·breakout=2-3ATR·트레일.
2. **setup별 stop**: 압축돌파=레인지저점 / reclaim=라벨 너머 / post-parabolic fade=거부wick+2R cap.
3. **무효화=setup별 구조 boundary**: 지지종가이탈/레인지복귀/추세선이탈. **무효화↔청산 시차가 EV 30-50% 잠식**. stop 멀리 이동 금지(no-retreat).
4. **sweep-reclaim 출구**: stop=sweep wick 너머, TP1=레인지 반대끝(2-3R), 무효화=sweep zone 재진입.
5. **freqtrade enter_tag→custom_exit/custom_stoploss**: 진입태그 carry→관리 분기 = ⑤-S0a carry→S1/S3/S5 레퍼런스.
6. **time-stop=thesis-confirmation deadline**: 추세형 느슨·fade/MR 빠른 데드라인.
7. **최적정지 이론**(Ekström/MDPI): 최적 출구=entry thesis+경로 의존 → myopic 단일규칙 차선 = 시나리오 분기 원리적 정당화(GBM prior).
- ⚠️ RR 수치 전부 문헌 prior(BTC/ETH perp·fee 재캘리), GitHub=아키텍처 패턴만, 학술=원리적 정당화. 출구 primitive 이미 빌드=라우팅 층(신규 출구수학 아님).

### scenario_type 라우팅 매트릭스 (A′ 본체)
| scenario_type | 무효화(A′) | 출구target | 타임스톱 | 트레일 |
|---|---|---|---|---|
| `""` MR-bounce | band 상실 | 가까운 반대 zone 2-3R | 빠른 deadline | 타이트 |
| breakout_retest/breakdown | retest_failed | structural_exit_target(S3✅) | 느슨 | 느슨 2-3ATR |
| sweep_reclaim | reclaim_failed | structural_exit_target | 빠른(3봉) | 타이트 |
| (공통) 4H MSS flip | 4h_mss_flip(SSOT) | — | — | — |

## 규율 scale-in / 물타기 vs 불타기 (GRADED §b·§6.5, Exa 딥 자료조사)
- **averaging down ≠ scaling in**(Cory Mitchell CMT): averaging down=반응적 추가(계획보다 위험↑=대표님 "안 타느니만 못함"). scaling in=총사이즈·레벨·리스크 진입 *전* 예산화. **차이=사전계획 여부** → scale-in 은 반드시 사전계획(enter1/enter2 + Σrisk 고정, 컷선이 추가레벨 아래). 반응적 물타기 영구금지.
- **컷도 최적속도 존재**(arxiv 2601.10812 Optimal Liquidation of Perpetual Contracts): 퍼프 청산=시장충격+펀딩+인벤토리+종료페널티 균형. 우리 규모(소액 testnet)는 충격 무시 → 테제 무효화 시 결정적 컷.
- **헷지=비용+basis risk**(Greeks.live): 손실 테제 구제용 상시헷지=procrastination(양쪽 펀딩=손실 2배). 헷지는 좁게(이벤트성 + 코어 유지 + 펀딩 우호 + time-boxed).

## 불타기 되돌림 트리거 근거 (개편 슬라이스 1)
- **decreasing 테이퍼가 정석**(QuantStrategy Math-Behind-Pyramiding): lot 2.0→1.0→0.5. 평단을 덜 움직여 SL/BE 논리적 거리 유지 → 조기손절 방지. Equal-unit/increasing=평단 급이동·위험증폭.
- **되돌림 진입(대표님 규율)**: 불타기는 이익 중 되돌림(pullback) 지점에서 추가(1% 이익방향 아님) — 평단 개선 + 추세 지속 확인. `config/settings.py:215 swing_pyramid_pullback_pct`(0.5%)가 이 트리거 파라미터이나 engine 소비처 0(dead, grep 확인) → 개편 슬라이스 1 배선.

## 스타일별 생애주기 (GRADED §d, Exa)
- ⭐**스타일별 RR/WR/빈도/holdtime** [WildandFree]: scalp(RR 1.0~1.5·WR 60~75%·빈도 20~50+·hold 초~분) / day(2~3·40~55%·3~10·분~시간) / swing(3~5·30~45%·0~2·일~주).
- **phase-fit** [Upper Hand Lab]: scalp=rotational/accumulation 우위, swing=clean expansion 우위. 스타일 단독 부족 → regime(phase)이 스타일 room 결정.
- **CRYPTO 현황**: `style_regime_size.py`(2026-06-30) — classify_regime_cell × style → down-only size factor(scalp×expansion·swing×accumulation→0.75). executor combined_mult 9번째 factor. 방향 veto 아님.
- ⚠️**승격 성적표 latent(실코드 0-A)**: `style_manager.py:269 position.trade_style = TradeStyle.SWING` in-place 덮어씀 → 진입 태그(SCALP) 소실 시 10_learn 성적표 오귀속(structure.md §7). 진입 태그 보존 필드 필요.

## 감사 findings (구 #12·#13 distill)
- **S0=0·S1=0**(#12). ⭐보완: tp_downward TP-vs-SL geometry 가드(Codex 적발 S2, correct-by-construction).
- **S2**: pyramiding 정책 이원화(style_manager.check_pyramid %-기반 vs pyramiding_engine.evaluate_addon R-기반 — 총위험 동일 heat 캡, 트리거 의미론 불일치) → backlog 단일 AddonDecision · TIME_STOP runner 절단(cohort) · lock-OFF 회귀테스트.
- **S1-uncert 해소**: ghost-drop 회계(userTrades SSOT+bounded exclusion+estimate 격리) · adopter stale(상류 reconcile 책임) = 코드변경 불요.
- **preset_safety broken 복구**(#13, Codex): 구 same-pair_id 그룹핑 → id-map 매칭(647건 → 313 매칭, STOP 판정 도달). daily-agg Sharpe(sqrt 252 정합) + lookahead now-bound.

## 생성 아이디어 (SOTA)
1. **R-multiple 사다리 부분익절**: 현 binary TP1+TP2 full → 0.25@1R·0.25@2R·runner trail. TIME_STOP 이 버리는 MFE 포착. order-path.
2. **RUNNER/EXHAUSTION SSOT 통합**: adaptive_time_stop·pre_tp_trail_defer·pre_tp_giveback 각자 runner 분류 → classify_runner_state 단일 SSOT(same-tick 모순·임계 drift 제거).
3. **evaluate_tp_downward 패턴을 TP2 mutate 전반 확대**: SL 은 set_stop_loss SSOT 통합됐으나 TP2(reanchor/tp_downward/promote 3경로) 직접 write → set_take_profit_2(ratchet_only_outward) SSOT.

## 미해결·후속
- 불타기 되돌림 트리거 pullback_pct·스타일별 add 캡·테이퍼 = 문헌 prior 후 봇ON cohort 정합(Stage-2, design-first-data-last).
- duplicate guard carve-out 계약 = 08_risk 와 조율(사전계획 leg / anti-martingale add-on 한정, 반응적 물타기 차단).
- 헷지(§c) = one-way venue blocker 해소 필수(binance_virtual·paper 둘 다 one-way). 매매 안정화 후 재개.
