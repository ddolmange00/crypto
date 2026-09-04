---
type: result
status: active
updated: 2026-09-05
tags: [crypto, v3, audit, weapons, observe, manage, market-view, surgery]
---

# 전수 감사(무기·시나리오·관리·신호·데이터) + 갈아엎기 수술 계획 (2026-09-05)

> 지시 원문(대표님): "무기들 너가 한번 전부 싹 검토해서 논리, 알고리즘 타당성 판단하고 수정할거 수정하고 최적화
> … 전략, 시나리오, 포지션관리, 시그널들, 수집하는 데이터가 적절하게 배정되는지, 수집되는 데이터가 타당한지
> … 목표는 기계적 퀀트가 아니라 시장에 따라 정교하게 대응하고 수익 극대화하며 매일 자가발전하는 트레이딩 시스템."
> 판정 = 대표님(09-05): 재기동 승인 · keepalive 는 "수동 종료면 부활 금지, 수동 기동부터 재개" · DOGE 제외 ·
> 노출 예산 승인 · 관리는 고정 R 이 아니라 유동적으로.
> 편성: opus 감사 4렌즈(A조 추세/돌파 9종 · B조 평균회귀/레벨/수급 10종 · 관측 데이터 · 유동적 관리 설계, 전부
> read-only) → lead 통합 판정 → opus 코더(편집 전용·셸 금지, 검증은 lead 가 창 1개로 일괄).
> 부검 = `session_20260905_trading_postmortem_and_redesign.md`.

## 1. 감사 결론 — 네 렌즈가 독립적으로 같은 곳을 가리켰다

### 1-1. 무기 횡단 결함 (개별 무기보다 우선)
| # | 결함 | 근거 | 영향 |
|---|---|---|---|
| C1 (S1) | **RR 게이트 부재** — 시나리오 검증은 "보상 ≥ 비용하한 0.303%"뿐(`scenario/geometry.py:≈101-103`), 06 도 목표 ≥0.303%·`entry_cost_r ≤0.33` 뿐. `reward_to_risk|min_rr` grep 0건. BM1 blueprint 만 자체 `reward<risk` 거부 | A·B조 동시 지목 | 목표 0.303% vs 정책 스톱 0.5%/1.0% = **RR 0.3~0.6 트레이드 무제한 승인**. 09-04 12건 중 이익 1 과 정합 |
| C2 (S1) | **무기 기하가 집행에서 무시됨** — `stop_fraction = max(policy, invalidation)`(`risk/engine.py:≈264`) 라 B조 전 무기의 구조 무효화(0.04~0.4%)는 항상 정책 상수에 덮임 | B조 | 무기별 SL·RR·노이즈 버퍼 튜닝이 "쓰이지 않는 기하" 위에서 이뤄짐 |
| C3 (S1) | **주문흐름·파생 데이터 소비 0** — `BAR_FLOW`(봉 정렬 CVD) organ 완비·스냅샷 탑재인데 무기 선언 0, OI 는 레포 전체 전략 소비자 0, funding 은 A6 숏 1종(방향 역전) | A·B조·데이터 | "건강한 풀백 vs 말기 분배"를 가르는 1차 판별자를 안 읽음 = 09-04 롱 6/6 손실 구조 |
| C4 (S1) | **시장관 부재** — 어떤 무기도 다른 심볼을 읽지 않음, 상관 클러스터 전 심볼 단일 상수 | A·B조·데이터 | 알트 롱 5개 = BTC 롱 ×5 |
| C5 (S2) | 진입 밴드(트리거봉 몸통 6.8~13.2bps) < 집행 노이즈(5~37bps) | B조 | "밴드 안 체결 = 리스크 ≤ 예산" 불변식이 이 무기군에선 불성립 |
| C6 (S2) | 무기 내부 ADX 게이트가 regime 게이트에 흡수된 죽은 필터(RF1/RF4/RF6) | B조 | 검증 이력 미전이 |
| C7 (S2) | 목표 레벨이 전 TF 혼합 레벨북에서 거리만으로 선택(3m HVN 도 목표 가능) — S 만 SWING·H1 제한 | B조 | |
| C8 (S2) | `StrategyState` 에 passive(의견은 내되 진입은 안 함) 상태 부재 → 강등 시 관측 표본 단절·셀 졸업 영구 불가 | B조 | 로스터 축소의 선행 조건 |
| C-6 (S2) | `leg1_frac_high_conf 0.55 < low_conf 0.80` — 고확신일수록 LEG1 이 작고 ADD 발화에 의존 | A조 | ADD 발화율 낮으면 역전 |
| F5 (S2) | **심볼별 독립 시계** — 한 틱 안에서 심볼 간 captured_at 이 수 초~수십 초 벌어짐 | 데이터 | 상대강도·BTC bias 의 물리적 전제 부재 |
| F1 (S2) | OBI depth limit 100 → BTC/ETH 에서 ±10bps 밴드 못 덮어 상시 unusable(심볼 편향 census) | 데이터 | |
| F3/F4 (S2) | regime H1 입력에 신선도 게이트 없음 · mark 외 필드 실패가 HEALTHY 에 미반영·조용히 드롭 | 데이터 | 피드 정지 무계측 |
| 밀도 | REST 예산 ~7% 사용, 진입 판정은 45s mark. 공개 WS(markPrice@1s·kline·bookTicker·depth) allowlist·재연결 골격·`LocalOrderBook` 이 이미 있고 미배선 | 데이터 | 한계는 예산이 아니라 배선 |
| 관리 | 고정 R 상수는 대부분 charter(κ=ATR 정규화)로 이미 단위 변환됨. **유동화 seam(`kind_giveback_mult`·`kind_sample_count`·`derive_shrinkage_k`)이 만들어져 있고 값만 비어 있음**(`charter.py:≈465-478` 이 n>0 이면 raise). MAE durable 극값·time-to-MFE 미기록 | 관리 설계 | 잔여 EV 매 틱 최적화는 다중검정·룩어헤드로 기각(문헌·설계 §7.1) |

### 1-2. 무기별 판정 (19종)
| 무기 | 판정 | 핵심 근거 |
|---|---|---|
| B_breakout_day | **활성**(1순위) | 돌파 3요소(구조·수용·거래량) 전부 요구 + 추격 상한 1.5ATR 기하. 결함: 리테스트 3봉 고정 → 6봉 창 |
| A5_htf_day_pullback | 활성 | 유일하게 replay 프로브 근거 다이얼. 결함: VOLUME_FLOW 부재, 진입 밴드 far edge = 트리거 종가 |
| A6_breakdown_short_swing | 수정 후 활성 | 논지 구현 밀도 최고(4중 데드캣). 결함: 펀딩 게이트 방향 역전(롱 과밀일 때 숏을 끔), 스톱이 반등 고점 미반영 |
| BM2_vol_contraction_scalp | 수정 후 활성 | 압축→확장 논지 정확. 결함: 스톱 후보 `max` = 가장 타이트(SMA20 에 붙음) |
| S_sweep_reversal_swing | **활성**(B조 1순위) | 논지·데이터·레벨(H1+ SWING) 전부 성립. 결함: SPEC/blueprint regime 불일치 1줄 |
| L1_fvg_reclaim_day | 수정 후 활성 | 유일하게 노이즈 바닥 보유. 결함: `_fresh` 가 종가만 봐 갭 관통을 못 잡음 |
| RF3_crowd_fade_scalp | 수정 후 활성 | z 파이프라인 lookahead-clean. 결함: taker 확인이 16분 묵은 5m 버킷 → BAR_FLOW 로 교체 |
| A_pullback_swing | **passive** | 풀백 정의 부재(깊이·거래량·HTF 구조 0), 강도식 역방향(이격 최대=확신 최대), 밴드두께 스톱(어제 노이즈 스톱 생산자), 1h 트리거 60분 지연. 09-04 6/6 손실 |
| BM1 | passive | 11조건 AND 과잉 접속 + 내부 모순(모멘텀 필터가 모멘텀 차단) → 발화 0 수렴 |
| BM3 | passive | Supertrend flip 지연 + 임펄스 상단 절반 진입 + 5m 트리거에 3ATR 스톱 |
| C1 | passive | 거래량 0 + 고정 strength 0.78 + 6 detector 다중비교 |
| C2 | passive(수정 후 재검토) | 폴/플래그 기하는 타당, 거래량 증거 0 |
| L2 | passive | 거리창 0.30ATR(0.075%) < 수수료 바닥 0.303% → 창의 75% 구조적 거부 |
| L3 | passive | 41개 기울기 격자 + 공허한 touch 계수 = 과최적화, 노이즈 바닥 없음 |
| L4 | passive | TP=BB 중앙선(0.08~0.15%) < 바닥 0.303%, RR ≤0.6 |
| RF1 | passive(VWAP 서브타입만 재검토) | Keltner+RSI50 교차 논리 모순(zero-fire 의심), "VWAP" 이 29봉 롤링 VWMA |
| RF4 | passive | 임계 0.0005 는 시스템 자체 정의(0.003)의 1/6 + **가격 트리거 없음(조건≠이벤트)** → 반복 진입 |
| RF6 | passive | 자인된 채굴 부분집합(+EV 포켓 선택) + 펀딩 flat 조건 자기모순 |
| R_gex | passive | day 정책 스톱 1.0% 대비 보상 ≈0.3% = RR≈0.3, max-pain pinning 의 crypto 유효성 근거 0 |

룩어헤드(S0): 네 렌즈 전부 **0건**(확정봉 절단·admission bound·z 자기제외·PIT 시계 다층).

## 2. 수술 계획 (슬라이스 · 소유 파일 · 검증)

**배치 1 (09-05 착수, 병렬 4)**
1. **06 RR 하드 게이트** — `RiskLimits.min_reward_to_risk` 1.2(prior), `reward_to_risk_below_floor` deny(수수료 바닥 직후·타깃 없는 intent 는 제외). 파일 risk/engine·models, config, bootstrap.
2. **시장관 층** — `observe/market_view.py`: 틱 공통 시계(F5) · BTC 선행 · `btc_bias(UP/DOWN/NEUTRAL)`(H4·H1 구조+regime) · 상대강도(gk_vol 정규화 1h/4h 수익률 랭크, 같은 close_time 기준) · 선별(BTC 항상, 롱=RS 1위 if bias≠DOWN, 숏=RS 최하 if bias≠UP) · 노출 예산(롱/숏 각 ≤2R, 넷 ≤2R). 04 arbiter/opportunity_gate 에 binary 유니버스 규칙(`market_view:not_selected`·`market_view:exposure_budget`), MarketView 부재 시 선별 미적용+사유(공급 0 회귀 금지).
3. **PASSIVE_OBSERVE + 로스터** — ACTIVE 7(B·A5·A6·BM2·S·L1·RF3) / PASSIVE 12. B 리테스트 6봉 창 · S regime 정합 · L1 갭 관통 판정.
4. **데이터 층** — OBI depth 500 · LSR 중복 fetch 제거 · 계정/계정 divergence 추가 · regime H1 신선도(라벨 유지+사유) · 부분 결측 사유 기록 · PRICE_FILTER tickSize.

**배치 2** 5. A6 펀딩 게이트→evidence 대칭 · A6 스톱에 반등 고점 · BM2 스톱 min · RF3 BAR_FLOW 배선. 6. **유동적 관리** M-A excursion 원장(MAE durable 극값·time-to-peak) → M-B 셀별 MFE/MAE 분위수 + `derive_shrinkage_k` 실측 → M-C `kind_giveback_mult`/`kind_sample_count` seam 점화(정책 v5, n=0 이면 book 값 = 현행) → M-D 시간축(charter v3). "논지 사망" 조기청산 = BTC bias 반전 × MFE<proof → 연속 소프트 배수(이진 게이트 금지).
**배치 3** 7. C2(정책 스톱 캡화) — blueprint 가 `min_stop_fraction` 을 알고 그 위에서 TP 를 잡는 계약 역전(정책급, 2렌즈+모델독립). 8. 진입 maker resting(풀백/레인지) + C5 밴드 폭. 9. 공개 WS(markPrice@1s·kline·bookTicker·depth+LocalOrderBook) + 15m 마감 이벤트 스캔 + manage mark 전용 갱신 + reducer 레인 큐.
**측정 계약** — 매일 00:05 KST: 진입 수·승률·E[R]·payoff·RR 분포·drift·deny census·선별/예산 적중·정지 시간. 정책 버전 코호트(v4/v5)로 판독. 2주 전엔 효과 단정 금지.

## 3. 대표님 판정 사항(잔여)
- keepalive 활성화 = control 레지스트리 staged 잡 커맨드 `bot start`→`bot keepalive` + jobs 이동(타 세션 작업 중이라 lead 미접촉).
- `min_reward_to_risk` 1.2 prior 동의(실현 RR 분포로 재산출 예정) · 노출 예산 2R/2R/2R · 활성 7/passive 12.

## 4. 실행 결과 (09-05, 배치 1~3 — 코더 8 편집 전용·셸 금지, lead 일괄 검증)
| 슬라이스 | 결과 |
|---|---|
| 06 RR 하드 게이트 | `RiskLimits.min_reward_to_risk` 1.2(prior) · `reward_to_risk_below_floor`(수수료 바닥 직후, 타깃 없는 intent 제외) · 다이얼/예시/라벨 · 기존 RR<1.2 픽스처 4건은 기하 불변·한도만 명시. ADD 레인 RR 게이트는 보고만(no-retreat 로 조여진 스톱에서 비가 발산 — 별도 판정) |
| 시장관 층 | `observe/market_view.py`(bias UP/DOWN/NEUTRAL = H1·H4 구조 일치 ∧ regime≠RANGE ∧ taker z 비모순 · RS = 변동성 정규화 1h/4h 분수 랭크 평균, 같은 close_time · 선별 · 노출 예산) · scan 틱 공통 시계·BTC 선행·관측행 `tick_as_of`/`market_view_json` · 04 게이트 `market_view:not_selected`/`:exposure_budget`(부재·stale 시 fail-open + 사유) · bootstrap 단일 홀더 주입 + 다이얼 `market_view.max_side_r/max_net_r`. Hurst 롤링 밴드는 측정 후 미채택 유지 |
| 로스터 | `StrategyState.PASSIVE_OBSERVE`(탐지·원장 O, materialize X — `REJECT:passive_observe`) · ACTIVE 7 / PASSIVE 12 · composition `runs_detectors` · scan `strategy_state=spec.state` · 데스크 "관측 전용" 칩 · B 리테스트 6봉 창 · S regime 정합(SPEC 쪽) · L1 갭 관통 판정 |
| 활성 무기 수정 | A6 펀딩 게이트 → 대칭 evidence(차단 0) · A6 스톱 = max(EMA20+1.5ATR, 반등 고점+0.25ATR) + noise_buffer 선언 · BM2 스톱 min(band.middle 제거) · RF3 taker → `BAR_FLOW.delta_z` organ(5m 버킷은 기록만) · RF3 RR 주석 → 06 게이트 |
| 데이터 층 | OBI depth 100→500(BTC 밴드는 여전히 부족 — 테스트에 명시) · LSR 중복 fetch 제거(13 GET/심볼) · regime H1 stale 라벨 유지+사유 · 결측 사유 census · PRICE_FILTER tickSize 수집(소비 미배선 — LevelConfig fingerprint 판정 대기) · D-3 계정/계정 divergence 생산 + allowlist + replay 컬럼(소비자 0, z 임계 재보정 필요) |
| WebSocket | `binance_streams.py` MarketStreamCache/Collector/StreamBackedPublicSource(markPrice@1s·kline 확정만·bookTicker·depth@100ms + LocalOrderBook 배선) · capture WS-first census seam · REST 폴백 byte-identical · 소켓 사망 = blind ≠ quiet · 정책 점검 S0 0 · REST 삭감은 다음 슬라이스 |
| 유동 관리 | `learn/excursion_stats.py`(position_excursions·management_coefficients, PIT 봉인) · exit_review 에 mae_r/peak_giveback/time_to_peak · `derive_shrinkage_k` 첫 소비 · charter `_shrinkage_weight(n,k)` 점화 · 정책 v5 · bootstrap 배선(excursion_store → exit_review·entry_pipeline) · 빈 store = book 값(데이터 롤백) |
| 일일 리포트 | `scripts/analysis/daily_self_review.py` + `daily_retro_notify.py` 전면 교체(죽은 V2 pack 리더) · 00:05 KST `--serve` · once-marker · 조정 후보 규칙(자동 적용 0). 봇 내부 레인 편입은 후속 |
| **회귀** | `tests/auto_trade` **6,281 passed, 1 skipped**(replay e2e 6건 = 스크립트 데이터셋 A5 기하 RR<1.2 → 테스트 config 로 RR 하한 명시 후 45/45) · `tests/` 514 passed(일일 리포트 반올림 허용오차 1건 정정 후 25/25) |

## 5. 재기동 실측 (09-05 07:38 KST, PID 31476)
- 부팅 `reconciling → running` 0.02s · 튜닝 `risk.per_leg_margin_fraction=0.1` 로드 · 심볼 5 · 열린 포지션 1 복귀 · Traceback 0.
- **시장관 층 가동**: `market view[1]: bias=neutral active=True long=[BTC, ETH] short=[BTC, XRP] ranks={ETH:1, SOL:2, BNB:3, XRP:4}` — 첫 틱부터 선별 활성.
- **WebSocket 실측 — 호스트 제약 발견**: 결합 스트림 연결·`bookTicker`·`depth@100ms` 정상(5심볼 로컬 호가북 60s 내 전부 synced), 그러나 `markPrice@1s`·`kline_*` 프레임은 **0**. 단일 스트림 프로브(`/ws/btcusdt@markPrice`, `@markPrice@1s`, `!markPrice@arr@1s`, `@kline_1m`, `@aggTrade`, `@miniTicker`, `continuousKline`)도 전부 연결은 되지만 **프레임 0**, `fstream-mm` 는 403. 오프라인 캔 프레임으로 파서는 3종 전부 정상 → 코드 결함이 아니라 **이 호스트(한국)에서 바이낸스 선물이 해당 스트림을 배달하지 않는 지역 제약**으로 판정. REST 폴백이 설계대로 mark·klines 를 계속 공급하므로 거동 무영향(census `mark=0 bars=0` 은 정직한 0). 후속: 무배달 스트림은 구독 제외 + "venue silent" WARN 1회, mark 지연 축소는 REST 주기 단축/`bookTicker` mid 활용으로 우회 검토.
