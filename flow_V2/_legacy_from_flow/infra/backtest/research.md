# infra/backtest — 자료조사 · 감사 findings (날짜 누적)

> 미러 스윕 #22 leaf (**마지막**). engine 미러 = `engine/infra/backtest/` (2956 LOC, 11 파일). 백테 인프라 — event-loop 시뮬레이터 + 데이터로더 + metrics + param_optimizer. **shadow_preset_runtime·small_alt_promotion(학습루프)에 피드 → lookahead=S0(§6).**
> 권위: 진행 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/infra/backtest/plan.md`.
> 검수 = backtester 1렌즈(data/metrics/optimizer, REFUTE) + 리드 read(simulator) + **Codex xhigh /codex-quant(simulator 단일파일 2번째 렌즈)** + 자급검증(5627 pytest + forming-tail 회귀).

---

## 2026-06-22 — ① 자료조사 (backtest lookahead/overfit/walk-forward SOTA, exa)
- ⭐**Nexural "Backtest Without Fooling Yourself"**(2026-05): ① **Lookahead = silent killer**(15m close 로 trigger→open 체결 = 4.2 Sharpe→live 0.3). ② **Overfitting**: >5 free params=curve-fitting. **Deflated Sharpe**(trial count 보정, ≥1.0) — "50 combos best 1.8 → deflated 0.7 = noise". ③ **Walk-Forward Efficiency(WFE)** = IS→OOS 전이율, ≥50% genuine edge·≥70% strong·<30% overfit.
- **CRYPTO 대조**: simulator=닫힌-바 필터·at_or_before(lookahead 방어 다수). param_optimizer=70/30 walk-forward holdout 有. **갭**=deflated-Sharpe/WFE 미적용(multiple-testing 보정 0)·forming-bar drop 누락(라이브 IMP-250 대비)·Sharpe √252 고정.

---

## 2026-06-22 — ③④⑤ 정밀 감사 (backtester 1렌즈 + 리드 read + Codex /codex-quant)

### 결론: **lookahead 코어 안전**(닫힌-바·at_or_before·US 21:00 게이트 검증). ⭐**S0-class 1건(forming-bar, 양 렌즈 합의)→수정** + S1 다수(intrabar/Sharpe/multiple-testing)→문서화/backlog.

### 렌즈 A — backtester (data_loader/enriched/us_indices/metrics/param_optimizer/report/fomc)
- **데이터 lookahead = NO**: us_indices at_or_before(US 종가 21:00 UTC 게이트 정확, us_indices_loader:31-33)·enriched at_or_before(future row 배제, enriched:66-81)·data_loader(Binance 완성봉). 5627 pytest PASS.
- **metrics net-R = YES**: `pnl_usdt = raw - entry_fee - exit_fee`(simulator:390) → PF/WR. R = pnl/initial_risk.
- **optimizer OOS = YES**: `_split_by_time` 70/30 시간순 walk-forward holdout(param_optimizer:60-66).
- 적발: ⭐S0-A forming-bar(data_loader end_ms=now, close_time 미검증)·S1-A Sharpe √252 고정(거래빈도 무관, TF 비교 부정확)·S1-B multiple-testing(grid 가 고정 holdout 반복평가, deflated-Sharpe 무)·S1-C break-even loss 분류·S2 fee 0.04% vs 실 0.05%·slippage 0.

### 렌즈 B — 리드 read + Codex xhigh /codex-quant (simulator.py 코어)
- ⭐**per-bar lookahead = CONFIRM 안전**(Codex): HTF 닫힌-바 필터 `b.ts+tf_delta<=current_ts`(`_closed_higher_slice`:281-304, bisect_right 경계 test-locked test_imp237:87). primary 바 i 는 `[:i+1]`+자신 close 만(미래 미참조). enriched at_or_before(future 배제).
- **fee/R = CONFIRM net**(simulator:390-394).
- ⭐**forming-bar = REFUTE→S0**(Codex+backtester 합의): data_loader 가 end_ms=now 로 받아 open_time 만 저장(close_time 미검증)→마지막 forming 봉 소비. **라이브 scanner 는 forming drop(IMP-250 market_data:244,319), 백테 로더는 누락 = parity 위반** + 학습루프 피드.
- ⭐**intrabar SL/TP = REFUTE→S1**(낙관): bullish-long/bearish-short 가 TP 우선(`_long_tp_priority`:457-464) — 보수적 SL-first 아님. gap-through 도 SL/TP 지정가 exact fill(:470,483).
- **진입 체결 = REFUTE→S1**: 신호가 exact fill, 슬리피지/미체결/next-open 모델 없음.

### ⭐ 보완 적용 (2건 + 회귀테스트)
1. **forming-bar drop(S0-class 수정)**: `data_loader._drop_forming_tail(candles, interval)` 신설 — `last_open + interval > now → drop`(라이브 IMP-250 parity). cache-hit·download 양 경로 적용(저장 前 drop=캐시 비확정봉 0). 회귀테스트(forming drop·closed 보존·빈입력). 1-bar magnitude·last-only 이나 lookahead class+parity 위반이라 수정.
2. **simulator docstring 정직 caveat**: lookahead 안전성(검증) + *낙관 모델링 가정*(intrabar TP-first·exact fill·fee 0.04%·slippage 0·Sharpe √252·multiple-testing) 명시 → 백테 수치를 ground-truth 오인 방지(SOTA "4.2→0.3 live" 죄악 차단). 핵심 가정을 silent 변경하지 않고 *공개*(스윙 상대비교 전용 caveat 강화).

### 기타 (S1/S2 — backlog, 핵심가정 silent 변경 금지)
| sev | finding | 처리 |
|---|---|---|
| S1 | param_optimizer multiple-testing(deflated-Sharpe/WFE 무) → 학습루프 과적합 위험 | backlog(§6 = Codex sign-off 필요한 신규 게이트 로직, 별도 slice) |
| S1 | Sharpe √252 고정 annualization(TF 무관) | backlog(metrics 정의 변경=과거 비교 영향, 신중) |
| S1 | intrabar TP-first 낙관(보수 SL-first 아님) | 문서화(핵심 모델 가정, 변경=전 결과 변동) |
| S2 | fee 0.04% vs 실 0.05%·slippage 0·funding 미반영 | 문서화 + backlog(fee VIP 파라미터화) |
| FP | safety hook: data_loader:26 `fapi.binance.com/klines` warning | **false-positive** — 공개 klines GET=§2 명시 허용(무인증·무서명, 주문/계좌 아님) |

### 생성 아이디어
1. ⭐**forming-bar drop**(=보완) — 라이브 parity·lookahead 차단. ⭐**정직 caveat 문서화**(=보완).
2. **deflated-Sharpe / WFE 게이트**(param_optimizer): trial count 보정 deflated-Sharpe(≥1.0) + WFE(IS/OOS≥0.5) 채택 게이트 → 과적합 파라미터의 live 오염 차단(SOTA). §6 = Codex sign-off.
3. **체결 현실화 옵션**: `CRYPTO_BACKTEST_CONSERVATIVE_FILL`(SL-first 강제 + slippage bps) 토글 → 낙관/보수 밴드로 net-R 구간 추정.

### 백로그
- deflated-Sharpe/WFE 게이트(§6 Codex) · Sharpe TF-aware annualization · fee VIP 파라미터+slippage 모델 · intrabar 보수 SL-first 옵션 · break-even 분류 문서화.

---

## 2026-07-05 — 외부 SOTA 교차검증: 레퍼런스 아키텍처·패리티 표준 (전면 감사 자료조사 트랙, P4 검증 스파인 근거)

### 오픈소스 레퍼런스 3축 비교 (다출처)
| 프로젝트 | 파이프라인 | 백테-라이브 통합 | 상태영속·복구 |
|---|---|---|---|
| **NautilusTrader** | event-driven + MessageBus, 단일스레드 결정론 코어 | **최상급 "no code changes"** — 단일 코드경로, 클록 추상화(backtest=데이터 타임스탬프, live=자연시간) | **crash-only**(startup=recovery 동일경로) + startup 시 venue report **reconciliation** |
| **Freqtrade** | loop 폴링(~5s 순차) | 부분 패리티 — 같은 전략코드지만 콜백 빈도 상이(공식 문서가 discrepancy 명시) | SQLite 영속, on-exchange 주문 재탐색 "best-effort" |
| **Hummingbot** | clock-tick(1s) 하이브리드 | V2 "backtestable" 표방 — 완전 패리티 **미검증** | connector 가 API 제출 前 in-flight 추적. 재시작 reconciliation 미검증 |

출처: [Nautilus Architecture](https://nautilustrader.io/docs/latest/concepts/architecture) · [Nautilus Live/Reconciliation](https://nautilustrader.io/docs/latest/concepts/live) · [Freqtrade Bot Basics](https://www.freqtrade.io/en/stable/bot-basics/) · [Hummingbot Architecture](https://hummingbot.org/blog/hummingbot-architecture---part-1/). Jesse/OctoBot 세부 = 미검증.

### event-driven vs loop 폴링 (개인 규모 판정)
- 합의: event-driven 의 진짜 이득은 latency 가 아니라 **①백테-라이브 코드 재사용 ②lookahead 원천차단 ③체결 현실성**. 개인 규모(분봉~시간봉·심볼 2~15)는 **loop 로 충분** — 전환 필요 지점은 intra-bar 정밀이 손익에 유의미해질 때·다venue 동시성뿐. "신뢰성 있는 지루한 시스템 > 화려한 시스템." 출처: [QuantStart Event-Driven Backtesting](https://www.quantstart.com/articles/Event-Driven-Backtesting-with-Python-Part-I/) · [Nautilus README](https://github.com/nautechsystems/nautilus_trader).
- **판정: 우리 시스템 event-bus 전환 기각(오버엔지니어링).** 실익의 본질 = "백테 하니스가 라이브와 같은 콜백경로를 쓰는가" → **패리티(P4)가 정답, 전면 재작성 아님**. 차용 최상 = Nautilus reconciliation 계약·crash-only(우리는 사실상 구현 — 계약 명문화 = **P5-3 ✅완료 2026-07-07**, `flow/infra/state/plan.md §6`).

### 백테-라이브 패리티 표준 처방 (기존 감사 findings 의 외부 grounding)
- **lookahead**: 신호=완성 캔들 종가, 진입=**다음 캔들 open**, 멀티-TF=상위 캔들 close 1-shift(가장 흔한 누설 벡터). 자동탐지 도구(Freqtrade lookahead-analysis)도 불완전(merge_asof 우회 실사례 issue #12507). → 우리 forming-bar drop 수정(위 2026-06-22 절)과 정합, "진입=exact fill" S1 은 next-open 모델로 정직화 대상.
- **fill 모델**: 최대 위험 = **touch-fill 낙관**(봉 극값 스침=체결 가정). limit 은 adverse selection("fill and be killed")으로 백테 승률 체계적 과대평가 — penetration delta(가격 관통 요구)가 완화 표준(VectorBT PRO "limit delta"). → 위 "intrabar TP-first 낙관" S1·"체결 현실화 옵션" 아이디어의 외부 근거. PaperBroker resting 시뮬도 동일 검증 대상(07 probe).
- **비용**: taker/maker fee + funding + slippage 3종 필수, 예상보다 **높게** 잡는 보수 마진이 관행. perp funding = 월 수 % carry(Freqtrade 도 funding 부재 시 "inaccurate" 공식 경고). → fee 0.04% vs 실 0.05%·slippage 0·funding 미반영 S2 의 우선순위 상향 근거.
- 출처: [Freqtrade Backtesting](https://www.freqtrade.io/en/stable/backtesting/) · [Lookahead-analysis](https://www.freqtrade.io/en/stable/lookahead-analysis/) · [issue #12507](https://github.com/freqtrade/freqtrade/issues/12507) · [arXiv 2407.16527](https://arxiv.org/pdf/2407.16527) · [arXiv 2502.18625](https://arxiv.org/pdf/2502.18625).

### P4 "one path, two clocks" 방향 (SYSTEM_FLOW_MAP Part C 스파인 C)
- 현 simulator = 신호+일부 게이트만 공유하는 별도 근사(scenario/thesis/EV/risk_engine/manage 미경유 — grep 0건 실증). 목표 = 시뮬레이터가 라이브 결정 spine 을 **동일 함수로 직접 호출**하고 클록만 교체. 최소 패리티(EV 게이트+risk_engine 통과)부터 증분 — EV prior 실배선(Stage-2) 전 선결이 원칙, 불가하면 "prior 검증=라이브 cohort 로만" 계약 명시(10_learn plan 참조).

## 2026-07-07 — scenario-path 검증 런 1차 (P4 Slice-2 사후)
- BTC 3y 15m OFF vs ON: trades 2890→1091(−62%), expectancy −0.202→−0.114R, MDD 68→39%, PF 0.77→0.83 — 전 리스크 지표 개선이나 **여전히 PF<1 → default 전환·prior ①승격 보류**(추가: ETH 런·funnel 카운터 재측정 후 재판정).
- funnel 561 미상 → ev 553+risk 8 해명 + silent 4경로 불변식 카운터화(커밋 참조).
- **tp2 관찰 교정(2026-07-07 ETH 런으로 반증)**: BTC ON(구코드 런)의 tp2=0 관찰로 "MR 경계 너머 = 구조적 도달 불가" 가설을 세웠으나, **ETH ON(신코드: p_win 주입·grade/alt 게이트·funnel 카운터 포함)은 tp2 exit 221건(13.5%)** — 과일반화였음. tp2 는 도달 가능하며 BTC tp2=0 은 구코드/심볼 특이 관찰. tp2 기하 재정의 판단은 근거 부족으로 기각(현행 유지), BTC 신코드 재런 시 재확인만.
- **ETH ON 결과(신코드)**: trades 1637(OFF 2202), PF 0.81(OFF 0.895), expectancy −0.088R(동일), MDD 44.7%(OFF 37.0%) — ETH 는 ON 열위(BTC 는 대폭 개선·심볼별 혼재). **funnel 불변식 실전 정합**: 5410=1275+3331+784+20+0(silent 전항 0). 판정 = default 전환·prior ①승격 보류 유지(양쪽 PF<1 — 전 엔진·min_score=0 토처 설정, 실 판정=paper 관찰).
